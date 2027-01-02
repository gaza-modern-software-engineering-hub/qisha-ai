import type { ReactNode } from 'react';
import { CircleCheck, CircleX, Info, TriangleAlert } from 'lucide-react';
import styles from './Alert.module.css';

export interface AlertProps {
  tone?: 'info' | 'success' | 'warning' | 'error';
  title?: string;
  children: ReactNode;
}

const ICONS = { info: Info, success: CircleCheck, warning: TriangleAlert, error: CircleX } as const;

export function Alert({ tone = 'info', title, children }: AlertProps) {
  const role = tone === 'error' || tone === 'warning' ? 'alert' : 'status';
  const Icon = ICONS[tone];
  const toneClass = tone === 'info' ? '' : styles[tone];
  return (
    <div className={`${styles.alert} ${toneClass}`.trim()} role={role}>
      <Icon className={styles.icon} size={20} aria-hidden="true" />
      <div>
        {title && <span className={styles.title}>{title}</span>}
        {children}
      </div>
    </div>
  );
}
