"""Full application-route regression tests without opening a network port."""

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import torch

from modelVF import configs as cfg
from modelVF.inference.combined_inference import CombinedScorer
from modelVF.inference.gameplay_alert_policy import GameplayAlertPolicy
from modelVF.pre_training.gameplay_features import make_gameplay_features


_BACKEND_DEPS = all(importlib.util.find_spec(name) is not None for name in
                    ('flask', 'requests', 'cryptography', 'PIL', 'zxingcpp'))
_BROWSER_DEPS = shutil.which('node') and (cfg.PROJECT_ROOT_DIR / 'frontend_ui/node_modules/@noble/hashes').is_dir()


class RequestsResponse:
    """Adapt an in-process Flask response to the existing requests client API."""

    def __init__(self, response):
        self.response = response
        self.status_code = response.status_code

    def json(self):
        return self.response.get_json()


@unittest.skipUnless(_BACKEND_DEPS, 'Full Flask runtime dependencies unavailable')
class ApplicationIntegrationTests(unittest.TestCase):
    @staticmethod
    def _verify(client, server):
        # Inject the scanner's output only; the verification route, age check,
        # proof creation and session lifecycle are the real implementation.
        response = client.post('/api/verification/sessions')
        assert response.status_code == 201
        verification_id = response.get_json()['session_id']
        status = client.get(f'/api/verification/sessions/{verification_id}')
        assert status.get_json()['status'] == 'waiting_for_photo'
        with patch.object(server.user_identaty_util, 'extract_identity_from_image', return_value={
            'status': 'ok', 'identity': {'birth_date': '1990-01-01'},
        }):
            response = client.post(f'/api/verification/sessions/{verification_id}/document',
                                   data={'document': (io.BytesIO(b'test fixture'), 'fixture.png')})
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['status'] == 'verified'
        assert response.get_json()['proof'] is not None
        status = client.get(f'/api/verification/sessions/{verification_id}')
        assert status.get_json()['status'] == 'verified'
        return verification_id

    @staticmethod
    def _signed_inputs(session, rows, points):
        """Run actual frontend feature extraction and both actual signing helpers."""
        script = """
import { readFileSync } from 'node:fs';
import { GameplayTelemetryCollector } from './frontend_ui/src/telemetry/gameplay-telemetry.ts';
import { importHmacKey, signGameplayPayload, signPoint } from './frontend_ui/src/telemetry/signing.ts';
const {session, rows, points}=JSON.parse(readFileSync(0,'utf8'));
const key=importHmacKey(session.hmac_secret);
const c=new GameplayTelemetryCollector();
let now=0;
c.recordBet(0,10,100,{durationMs:80,misclick:false});
const gameplay=[];
for(const row of rows){
  now+=row.gap_s*1000;
  const sample=c.recordBet(now,row.bet,row.balance_before,{durationMs:row.click_ms,misclick:row.misclick===1});
  if(sample){
    const payload=JSON.stringify({step:sample.step,features:sample.features});
    gameplay.push({user_id:session.user_id,payload,signature:signGameplayPayload(key,session.user_id,payload)});
  }
}
const cursor=points.map(p=>({...p,user_id:session.user_id,signature:signPoint(key,p.x,p.y,p.timestamp)}));
console.log(JSON.stringify({gameplay,cursor}));
"""
        child = subprocess.run(['node', '--input-type=module', '-e', script],
                               input=json.dumps({'session': session, 'rows': rows, 'points': points}),
                               cwd=cfg.PROJECT_ROOT_DIR, text=True, capture_output=True, timeout=20)
        if child.returncode:
            raise AssertionError(child.stderr)
        return json.loads(child.stdout)

    @unittest.skipUnless(_BROWSER_DEPS, 'Frontend signing dependencies unavailable')
    def test_verified_session_both_models_and_federation_regression(self):
        import app as server
        from modelVF.federated_learning import fl_server
        from modelVF.pre_training.dataset import get_session_splits
        import inference_engine

        # Use an ordinary held-out participant fixture chosen by length, not
        # by the model's score. Decisions are compared, not forced to pass.
        if not cfg.DEFAULT_TACD_DIR.exists():
            self.skipTest('TACD data unavailable for cursor integration fixture')
        test_sessions = get_session_splits(seed=0)[2]
        fixture = next((s for s in test_sessions if len(s['events']) >= 32), None)
        if fixture is None:
            self.skipTest('No sufficiently long held-out cursor fixture')
        points = []
        for x, y, ts in fixture['events']:
            if points and ts <= points[-1]['timestamp']:
                continue
            points.append(dict(x=round(x), y=round(y), timestamp=int(ts),
                               width=fixture['width'], height=fixture['height']))
        rows = [dict(step=i, gap_s=1.5 + (i % 7) * .3, bet=5 + (i % 6) * 2,
                     balance_before=100 + (i % 5) * 10, click_ms=60 + (i % 9) * 8,
                     misclick=int(i % 13 == 0)) for i in range(1, 71)]
        expected = make_gameplay_features(rows)
        actual_gameplay = CombinedScorer.from_checkpoints(gameplay_path=cfg.GAMEPLAY_CHECKPOINT_PATH)
        original_hash = hashlib.sha256(cfg.DEFAULT_CHECKPOINT_PATH.read_bytes()).hexdigest()
        cursor_traces = []

        with tempfile.TemporaryDirectory() as directory:
            for enabled in (False, True):
                # Separate FL checkpoint for each identical cursor run; never
                # mutate the repository's trained model during a test.
                path = Path(directory) / f'cursor-{enabled}.pt'
                shutil.copy2(cfg.DEFAULT_CHECKPOINT_PATH, path)
                aggregator = fl_server.FederatedAggregator(checkpoint_path=path, aggregation_round_size=1)
                fl_client = fl_server.fl_app.test_client()
                model, mean, std = inference_engine.load_model(path)
                with patch.object(fl_server, 'AGGREGATOR', aggregator), \
                     patch.object(server, 'ML_MODEL', model), patch.object(server, 'ML_MEAN', mean), \
                     patch.object(server, 'ML_STD', std), \
                     patch.object(server, 'GAMEPLAY_SCORER', actual_gameplay if enabled else None), \
                     patch.dict(server.active_sessions, {}, clear=True), \
                     patch.dict(server.verification_sessions, {}, clear=True), \
                     patch.object(inference_engine.requests, 'get', side_effect=lambda *_a, **_k:
                                  RequestsResponse(fl_client.get(cfg.FL_MODEL_ENDPOINT))), \
                     patch.object(inference_engine.requests, 'post', side_effect=lambda *_a, **kwargs:
                                  RequestsResponse(fl_client.post(cfg.FL_SUBMIT_ENDPOINT, json=kwargs['json']))), \
                     patch.object(server, 'evaluate_session_window', wraps=server.evaluate_session_window) as cnn_calls, \
                     torch.random.fork_rng(devices=[]):
                    torch.manual_seed(0)
                    client = server.app.test_client()
                    verification_id = self._verify(client, server)
                    response = client.post('/api/session/start', json={'verification_session_id': verification_id})
                    self.assertEqual(response.status_code, 200)
                    session = response.get_json()
                    self.assertEqual(session['gameplay_shadow'], enabled)
                    self.assertEqual(session['fl_round'], aggregator.round_number)
                    inputs = self._signed_inputs(session, rows, points)
                    self.assertEqual(len(inputs['gameplay']), len(expected))
                    policy = GameplayAlertPolicy()
                    monitor = server.active_sessions[session['user_id']]['gameplay_shadow']
                    if enabled:
                        for envelope, (step, vector) in zip(inputs['gameplay'], expected):
                            result = client.post('/api/telemetry/gameplay', json=envelope)
                            self.assertEqual(result.status_code, 200)
                            result = result.get_json()
                            score = actual_gameplay.gameplay.score_features(vector).item()
                            self.assertEqual(result['step'], step)
                            self.assertAlmostEqual(result['gameplay_handoff_score'], score, places=6)
                            self.assertEqual(result['shadow_alert'], policy.observe(step, score))
                        self.assertEqual(server.active_sessions[session['user_id']]['alert_strikes'], 0)
                        self.assertIsNone(server.active_sessions[session['user_id']]['dp_weight_delta'])
                    else:
                        unavailable = client.post('/api/telemetry/gameplay', json=inputs['gameplay'][0])
                        self.assertEqual(unavailable.status_code, 503)
                    decisions = []
                    for point in inputs['cursor']:
                        response = client.post('/api/telemetry/submit', json=point)
                        decisions.append((response.status_code, response.get_json()))
                        if response.get_json()['message'] == 'stop':
                            break
                    self.assertGreater(cnn_calls.call_count, 0)
                    result = client.post('/api/session/end', json={'user_id': session['user_id']})
                    self.assertEqual(result.status_code, 200)
                    self.assertNotIn(session['user_id'], server.active_sessions)
                    if enabled:
                        self.assertIsNone(monitor.latest)
                    cursor_traces.append(decisions)

            # Exercise the original DP/FedAvg submission and checkpoint save
            # independently if the cursor fixture itself ended before a flush.
            path = Path(directory) / 'federated-round.pt'
            shutil.copy2(cfg.DEFAULT_CHECKPOINT_PATH, path)
            aggregator = fl_server.FederatedAggregator(checkpoint_path=path, aggregation_round_size=1)
            before = aggregator.round_number
            model, mean, std = inference_engine.load_model(path)
            window = torch.tensor(fixture['windows'][0], dtype=torch.float32)
            normalized = (window - mean) / std
            delta = inference_engine.compute_dp_weight_delta(model, normalized, normalized,
                                                            is_minor_label=0, is_handoff_label=0)
            with patch.object(fl_server, 'AGGREGATOR', aggregator), \
                 patch.object(inference_engine.requests, 'post', side_effect=lambda *_a, **kwargs:
                              RequestsResponse(fl_server.fl_app.test_client().post(cfg.FL_SUBMIT_ENDPOINT, json=kwargs['json']))):
                result = inference_engine.push_dp_delta_to_fl_server({'dp_weight_delta': delta, 'dp_window_count': 1, 'alert_strikes': 0})
            self.assertEqual(result['status'], 'aggregated_new_global_model')
            self.assertEqual(aggregator.round_number, before + 1)
            self.assertEqual(torch.load(path, weights_only=True)['fl_round'], before + 1)

        self.assertEqual(cursor_traces[0], cursor_traces[1], 'Optional gameplay scoring changed cursor decisions')
        self.assertEqual(hashlib.sha256(cfg.DEFAULT_CHECKPOINT_PATH.read_bytes()).hexdigest(), original_hash)


if __name__ == '__main__':
    unittest.main()
