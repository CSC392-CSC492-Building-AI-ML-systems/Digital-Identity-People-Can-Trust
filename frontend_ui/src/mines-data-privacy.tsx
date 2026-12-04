export function MinesDataPrivacyScreen() {
  return (
    <main className="grid min-h-svh place-items-center bg-[#221057] px-8 py-12 text-white">
      <article className="w-full max-w-2xl space-y-6" aria-labelledby="privacy-title">
        <p className="text-3xl font-semibold tracking-tight text-[#ff00aa]">Safebet</p>
        <h1 id="privacy-title" className="text-3xl font-semibold">Data &amp; privacy</h1>
        <div className="space-y-4 text-base leading-relaxed text-white/90">
          <p>
            We collect click timings, the game controls you interact with, your bet amounts,
            and your balance to help detect changes in who is playing. If we detect a
            significant change, we may pause play and ask you to verify your age again.
          </p>
          <p>Summary behavior patterns may also help improve our detection system.</p>
        </div>
        <p className="border-t border-white/20 pt-5 text-sm text-white/70">
          Your game remains open in its original tab. Close this tab to return to it.
        </p>
      </article>
    </main>
  );
}
