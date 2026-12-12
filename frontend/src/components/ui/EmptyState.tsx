import type { ReactNode } from 'react';
import { Inbox } from 'lucide-react';
import styles from './State.module.css';

export interface EmptyStateProps {
  title: string;
  description?: string;
  action?: ReactNode;
}

export function EmptyState({ title, description, action }: EmptyStateProps) {
  return (
    <div className={styles.state}>
      <Inbox size={32} aria-hidden="true" />
      <h2 className={styles.title}>{title}</h2>
      {description && <p>{description}</p>}
      {action}
    </div>
  );
}
