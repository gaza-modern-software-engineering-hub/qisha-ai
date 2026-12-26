/** Exact handoff SVG paths for the Smart Data Import screen (decorative: always aria-hidden). */
const PATHS = {
  import: '<path d="M12 15V4M8 8l4-4 4 4"/><path d="M4 15v3a2 2 0 002 2h12a2 2 0 002-2v-3"/>',
  programs: '<path d="M12 3l9 5-9 5-9-5 9-5z"/><path d="M3 13l9 5 9-5"/>',
  governance:
    '<path d="M12 3l8 3v6c0 4.500-3.200 7.800-8 9-4.800-1.200-8-4.500-8-9V6l8-3z"/><path d="M8.500 12l2.500 2.500 4.500-5"/>',
  search: '<circle cx="11" cy="11" r="6.500"/><path d="M16 16l4.500 4.500"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  check: '<path d="M5 12.500l4.500 4.500L19 7.500"/>',
  empty: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 15l3-3 3 2 4-5"/>',
  dl: '<path d="M12 4v11M8 11l4 4 4-4"/><path d="M4 18v1a2 2 0 002 2h12a2 2 0 002-2v-1"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 002 2h6a2 2 0 002-2l1-12M9 7V4h6v3"/>',
  warn: '<path d="M12 3l10 18H2L12 3z"/><path d="M12 10v5M12 18h.01"/>',
  err: '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v5h1"/>',
  retry: '<path d="M20 11a8 8 0 10-2.300 5.700"/><path d="M20 5v6h-6"/>',
  sheet: '<rect x="3" y="4" width="18" height="16" rx="2.500"/><path d="M3 10h18M3 15h18M9 4v16"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  spin: '<path d="M12 3a9 9 0 019 9" /><path d="M12 21a9 9 0 01-9-9" opacity=".35"/>',
  ok: '<circle cx="12" cy="12" r="9"/><path d="M8 12.500l2.800 2.800L16 9.500"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
} as const;

export type ImportIconName = keyof typeof PATHS;

export function ImportIcon({ name, className }: { name: ImportIconName; className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      width="20"
      height="20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      dangerouslySetInnerHTML={{ __html: PATHS[name] }}
    />
  );
}
