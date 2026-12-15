export function DemoStrip() {
  return (
    <div
      role="status"
      className="border-b border-black/40 bg-amber-950 px-4 py-1 text-center text-[11px] font-medium tracking-wide text-amber-200/90 dark:border-white/10"
    >
      Local preview with demo fixture data — not real GitHub data. Real backend APIs are used;
      rows were seeded locally (backend/scripts/seed_demo_data.py).
    </div>
  );
}
