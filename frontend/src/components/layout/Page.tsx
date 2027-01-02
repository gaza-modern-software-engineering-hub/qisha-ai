import type { HTMLAttributes } from 'react';
import styles from './Page.module.css';

export function Page({ className = '', ...rest }: HTMLAttributes<HTMLElement>) {
  return <main className={`${styles.page} ${className}`.trim()} {...rest} />;
}

export function Stack({ className = '', ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={`${styles.stack} ${className}`.trim()} {...rest} />;
}
