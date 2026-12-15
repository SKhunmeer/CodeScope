type IconProps = { className?: string };

function base(children: React.ReactNode, className?: string) {
  return (
    <svg
      className={className ?? "h-4 w-4 shrink-0"}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export const I = {
  overview: (p: IconProps) =>
    base(
      <>
        <rect x="3" y="3" width="7" height="9" rx="1" />
        <rect x="14" y="3" width="7" height="5" rx="1" />
        <rect x="14" y="12" width="7" height="9" rx="1" />
        <rect x="3" y="16" width="7" height="5" rx="1" />
      </>,
      p.className,
    ),
  repo: (p: IconProps) =>
    base(
      <>
        <path d="M4 4a2 2 0 0 1 2-2h12a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H6a2 2 0 0 1-2-2z" />
        <path d="M4 18a2 2 0 0 1 2-2h13" />
      </>,
      p.className,
    ),
  pr: (p: IconProps) =>
    base(
      <>
        <circle cx="6" cy="5" r="2.5" />
        <circle cx="6" cy="19" r="2.5" />
        <circle cx="18" cy="5" r="2.5" />
        <path d="M6 7.5v9M18 7.5v4a2 2 0 0 1-2 2H8.5" />
      </>,
      p.className,
    ),
  spark: (p: IconProps) =>
    base(
      <path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" />,
      p.className,
    ),
  history: (p: IconProps) =>
    base(
      <>
        <path d="M3 12a9 9 0 1 0 3-6.7" />
        <path d="M3 4v5h5M12 7v5l3 2" />
      </>,
      p.className,
    ),
  chart: (p: IconProps) =>
    base(
      <>
        <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
      </>,
      p.className,
    ),
  gear: (p: IconProps) =>
    base(
      <>
        <circle cx="12" cy="12" r="3" />
        <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06A1.65 1.65 0 0 0 15 19.4a1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.6 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.6a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9c.24.6.86 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.65 0-1.27.4-1.51 1z" />
      </>,
      p.className,
    ),
  collapse: (p: IconProps) =>
    base(<path d="M15 6l-6 6 6 6" />, p.className),
  expand: (p: IconProps) =>
    base(<path d="M9 6l6 6-6 6" />, p.className),
  sun: (p: IconProps) =>
    base(
      <>
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
      </>,
      p.className,
    ),
  moon: (p: IconProps) => base(<path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z" />, p.className),
  menu: (p: IconProps) => base(<path d="M4 7h16M4 12h16M4 17h16" />, p.className),
  x: (p: IconProps) => base(<path d="M6 6l12 12M18 6L6 18" />, p.className),
  check: (p: IconProps) => base(<path d="M4 12.5l5 5L20 6.5" />, p.className),
};
