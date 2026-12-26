import darkUrl from '../../assets/brand/qisha-logo-dark.png';
import lightUrl from '../../assets/brand/qisha-logo-transparent-light.png';
import symbolUrl from '../../assets/brand/qisha-symbol-dark.png';
import styles from './Logo.module.css';

/**
 * Frost & Gold logo variants. All are recolours of the official qisha-logo.png (355x138, same geometry):
 * - dark:   transparent, for navy backgrounds (frost-blue symbol, gold dot + tagline, white wordmark)
 * - light:  transparent, original colours, for light backgrounds
 * - symbol: compact symbol (76x98) for the collapsed navigation rail
 * The original qisha-logo.png is kept unchanged in assets/brand as the official source.
 */
/**
 * Central logo sizes (px, rendered width). Every place that shows the logo takes its size from here, so a size change
 * is made once. The aspect ratio always comes from the source asset.
 */
export const LOGO_SIZES = {
  /** Expanded sidebar and the mobile navigation drawer (same Sidebar component). */
  sidebar: 140,
  /** Collapsed sidebar rail symbol. */
  rail: 38,
  /** Login panel (desktop). */
  login: 210,
  /** Login panel on compact heights and phones. */
  loginCompact: 182,
  /** Foundation page (placeholder at `/`). */
  foundation: 148,
} as const;

export type LogoVariant = 'dark' | 'light' | 'symbol';

const SOURCES: Record<LogoVariant, { src: string; w: number; h: number }> = {
  dark: { src: darkUrl, w: 355, h: 138 },
  light: { src: lightUrl, w: 355, h: 138 },
  symbol: { src: symbolUrl, w: 76, h: 98 },
};

export function Logo({
  width = LOGO_SIZES.foundation,
  alt = 'QISHA',
  variant = 'light',
}: {
  width?: number;
  alt?: string;
  variant?: LogoVariant;
}) {
  const s = SOURCES[variant];
  return (
    <img
      className={styles.logo}
      src={s.src}
      width={width}
      height={Math.round((width * s.h) / s.w)}
      alt={alt}
      data-logo={variant}
    />
  );
}
