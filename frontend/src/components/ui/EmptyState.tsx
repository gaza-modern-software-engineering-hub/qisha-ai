import type { ReactNode, Ref } from 'react';
import { Inbox } from 'lucide-react';
import styles from './State.module.css';

export interface EmptyStateProps {
  title: string;
  description?: string;
  action?: ReactNode;
  /** Set when the state is the whole page: its title becomes the focusable level-one heading. */
  headingRef?: Ref<HTMLHeadingElement>;
}

export function EmptyState({ title, description, action, headingRef }: EmptyStateProps) {
  const Heading = headingRef ? 'h1' : 'h2';
  return (
    <div className={styles.state}>
      <Inbox size={32} aria-hidden="true" />
      <Heading ref={headingRef} tabIndex={headingRef ? -1 : undefined} className={styles.title}>
        {title}
      </Heading>
      {description && <p>{description}</p>}
      {action}
    </div>
  );
}
