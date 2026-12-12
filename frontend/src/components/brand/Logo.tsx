import logoUrl from '../../assets/brand/qisha-logo.png';
import styles from './Logo.module.css';

// Official logo, byte-identical copy of assets/branding/qisha-logo.png (355x138 PNG).
export function Logo({ width = 148, alt = 'QISHA' }: { width?: number; alt?: string }) {
  return (
    <img
      className={styles.logo}
      src={logoUrl}
      width={width}
      height={Math.round((width * 138) / 355)}
      alt={alt}
    />
  );
}
