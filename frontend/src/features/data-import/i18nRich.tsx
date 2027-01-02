import { Fragment, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import styles from './DataImport.module.css';

/** A number or Latin token, isolated LTR with tabular numerals in both languages. */
export function Num({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={`${styles.num}${className ? ` ${className}` : ''}`}>{children}</span>;
}

/**
 * Translates a `dataImport.*` string and lets placeholders ({{n}}) be React nodes (e.g. <Num>).
 * Missing placeholders are left visible rather than silently dropped.
 */
export function useRich() {
  const { i18n, t } = useTranslation();
  return (key: string, values: Record<string, ReactNode> = {}): ReactNode => {
    const raw = i18n.getResource(i18n.language, 'translation', `dataImport.${key}`) ?? t(`dataImport.${key}`);
    const parts = String(raw).split(/(\{\{\w+\}\})/g);
    return (
      <>
        {parts.map((part, i) => {
          const m = /^\{\{(\w+)\}\}$/.exec(part);
          return <Fragment key={i}>{m ? (values[m[1]] ?? part) : part}</Fragment>;
        })}
      </>
    );
  };
}

/** Plain-string translation within the dataImport namespace. */
export function useT() {
  const { t } = useTranslation();
  return (key: string, values?: Record<string, string | number>): string =>
    values ? t(`dataImport.${key}`, values) : t(`dataImport.${key}`);
}
