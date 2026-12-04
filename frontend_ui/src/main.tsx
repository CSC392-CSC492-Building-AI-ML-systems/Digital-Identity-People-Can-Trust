import { StrictMode, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Navigate, Routes, Route, useNavigate } from 'react-router';
import CircleHelp from 'lucide-react/dist/esm/icons/circle-help.mjs';
import { Button } from './components/ui/button';
import { Input } from './components/ui/input';
import { Label } from './components/ui/label';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from './components/ui/tooltip';
import { AgeVerificationFailureScreen, AgeVerificationScreen, PhoneDocumentScanner } from './age-verification';
import { MinesGameScreen } from './mines-game';
import {
  loginUser,
  readAuthSession,
  registerUser,
  writeAuthSession,
} from './lib/auth';
import { VERIFICATION_STORAGE_KEY } from './telemetry/use-telemetry';
import { MinesDataPrivacyScreen } from './mines-data-privacy';
import './styles.css';

function OpeningScreen() {
  const navigate = useNavigate();

  return (
    <main className="grid min-h-svh place-items-center bg-[#221057] px-6 py-12 text-white">
      <section className="flex w-full max-w-3xl flex-col items-center" aria-labelledby="welcome-title">
        <h1 id="welcome-title" className="text-center text-[2.25rem] leading-[1.15] font-semibold tracking-[-0.025em] sm:text-[3rem]">
          Welcome to <span className="text-[#ff00aa]">Safebet</span>
        </h1>

        <ul className="mt-10 grid max-w-full list-disc gap-4 pl-7 text-base leading-[1.5] sm:mt-12 sm:gap-5 sm:text-xl">
          <li>
            Gambling, but with safeguards to allow <u>only</u> those 19+
          </li>
          <li>Your play profile stays on this device</li>
        </ul>

        <div className="mt-10 flex w-full max-w-sm flex-col gap-3 sm:mt-12">
          <Button type="button" variant="secondary" size="lg" className="h-11 cursor-pointer px-6 text-base" onClick={() => navigate('/register')}>
            Get Started
          </Button>
          <Button type="button" variant="ghost" size="lg" className="h-11 cursor-pointer px-6 text-base text-white hover:bg-white/10 hover:text-white" onClick={() => navigate('/login')}>
            Log In
          </Button>
        </div>
      </section>
    </main>
  );
}

function AuthScreen({ mode }: { mode: 'register' | 'login' }) {
  const isRegistration = mode === 'register';
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function onSubmit() {
    setError('');
    setBusy(true);
    try {
      const session = isRegistration
        ? await registerUser(username, password)
        : await loginUser(username, password);
      writeAuthSession(session);
      sessionStorage.removeItem(VERIFICATION_STORAGE_KEY);
      navigate('/verify-age');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-svh place-items-center bg-[#221057] px-6 py-12 text-white">
      <section className="w-full max-w-[380px]" aria-labelledby="auth-title">
        <h1 id="auth-title" className="text-center text-[2.25rem] leading-[1.15] font-semibold tracking-[-0.025em] sm:text-[3rem]">
          {isRegistration ? 'Register' : 'Log In'}
        </h1>

        <p className="mt-5 text-center text-base text-white/85">
          {isRegistration ? 'Already have an account? ' : 'Don’t have an account? '}
          <Link to={isRegistration ? '/login' : '/register'} className="font-medium text-[#ff72cf] underline-offset-4 hover:underline focus-visible:rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white">
            {isRegistration ? 'Log in' : 'Register'}
          </Link>.
        </p>

        <form
          className="mt-12 space-y-5"
          onSubmit={(event) => {
            event.preventDefault();
            void onSubmit();
          }}
        >
          <div className="space-y-2">
            <Label htmlFor="username">Username</Label>
            <Input
              id="username"
              name="username"
              type="text"
              autoComplete="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              className="h-11 border-white/35 bg-white text-slate-950"
              required
              minLength={3}
              maxLength={32}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              name="password"
              type="password"
              autoComplete={isRegistration ? 'new-password' : 'current-password'}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="h-11 border-white/35 bg-white text-slate-950"
              required
              minLength={6}
            />
          </div>

          {error ? <p role="alert" className="text-sm text-rose-200">{error}</p> : null}

          <div className="pt-7">
            {isRegistration ? (
              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      type="submit"
                      variant="secondary"
                      size="lg"
                      disabled={busy}
                      className="h-11 w-full cursor-pointer gap-2 px-4 text-sm sm:text-base"
                    />
                  }
                >
                  {busy ? 'Creating account…' : 'Create account & verify age'}
                  <CircleHelp aria-hidden="true" className="size-4 shrink-0 opacity-70" />
                </TooltipTrigger>
                <TooltipContent className="max-w-64 text-left leading-relaxed">
                  We save your username in a local database, then require a 19+ age proof before you can play. We do not store your date of birth.
                </TooltipContent>
              </Tooltip>
            ) : (
              <Button type="submit" variant="secondary" size="lg" disabled={busy} className="h-11 w-full cursor-pointer px-4 text-base">
                {busy ? 'Logging in…' : 'Log In'}
              </Button>
            )}
          </div>
        </form>
      </section>
    </main>
  );
}

function RequireAuth({ children }: { children: ReactNode }) {
  const auth = readAuthSession();
  if (!auth) return <Navigate to="/login" replace />;
  return children;
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <TooltipProvider>
        <Routes>
          <Route path="/" element={<OpeningScreen />} />
          <Route path="/register" element={<AuthScreen mode="register" />} />
          <Route path="/login" element={<AuthScreen mode="login" />} />
          <Route path="/verify-age" element={<RequireAuth><AgeVerificationScreen /></RequireAuth>} />
          <Route path="/verify-age/success" element={<Navigate to="/verify-age" replace />} />
          <Route path="/verify-age/failure" element={<AgeVerificationFailureScreen />} />
          <Route path="/verify-age/scan" element={<PhoneDocumentScanner />} />
          <Route path="/mines" element={<RequireAuth><MinesGameScreen /></RequireAuth>} />
          <Route path="/mines/data-privacy" element={<MinesDataPrivacyScreen />} />
        </Routes>
      </TooltipProvider>
    </BrowserRouter>
  </StrictMode>,
);
