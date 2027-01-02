import { useState } from 'react';
import type { StepContext } from '../context';
import { Num, useRich, useT } from '../i18nRich';
import { BackButton, Footer, NextButton, Panel } from '../parts/Panel';
import { NoteBox, SkeletonRows, StateBox } from '../parts/StateBox';
import { continueBlockedReason } from '../wizard';
import styles from '../DataImport.module.css';

export function PreviewStep({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const rich = useRich();
  const { data, preview, state } = ctx;
  const [scrolled, setScrolled] = useState(false);
  const reason = continueBlockedReason(state, preview);
  const replace = () => {
    ctx.resetPreview();
    ctx.dispatch({ type: 'REMOVE_FILE', data });
  };
  let body;
  if (preview === 'loading') body = <SkeletonRows rows={7} height={24} />;
  else if (preview === 'empty')
    body = <StateBox kind="empty" prefix="e2" onRetry={ctx.resetPreview} onReplace={replace} />;
  else if (preview === 'failure')
    body = <StateBox kind="failure" prefix="f2" onRetry={ctx.resetPreview} onReplace={replace} />;
  else
    body = (
      <>
        <div
          className={`${styles.tw}${scrolled ? ` ${styles.scrolled}` : ''}`}
          tabIndex={0}
          role="region"
          aria-label={t('tbl_l')}
          onScroll={(e) => setScrolled(Math.abs(e.currentTarget.scrollLeft) > 2)}
        >
          <table className={styles.sheet}>
            <thead>
              <tr className={styles.ltr}>
                <th className={styles.rn} aria-hidden="true" />
                {data.columns.map((c) => (
                  <th key={c.letter} aria-hidden="true">
                    {c.letter}
                  </th>
                ))}
              </tr>
              <tr className={styles.hd}>
                <th className={styles.rn} scope="col">
                  <span className={styles.sr}>#</span>
                </th>
                {data.columns.map((c) => (
                  <th key={c.letter} scope="col" dir="ltr" style={{ textAlign: 'start' }}>
                    {c.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.previewRows.map((row, i) => (
                <tr key={i}>
                  <th className={styles.rn} scope="row">
                    {i + 1}
                  </th>
                  {row.map((cell, j) => (
                    <td
                      key={j}
                      className={`${styles.v}${cell ? '' : ` ${styles.mu}`}${/^\d+$/.test(cell) && j === 4 ? ` ${styles.nu}` : ''}`}
                    >
                      {cell ? cell : '—'}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className={styles.tcap}>
          <span>
            {rich('cap', {
              n: <Num>{data.previewRows.length}</Num>,
              t: <Num>{data.file.rows}</Num>,
              c: <Num>{data.file.columns}</Num>,
            })}
          </span>
          <span>{t('cap_e')}</span>
        </div>
      </>
    );
  return (
    <Panel
      titleKey="p"
      footer={
        <Footer
          left={<BackButton onClick={() => ctx.dispatch({ type: 'BACK' })} />}
          right={
            <NextButton
              reasonKey={reason}
              onActivate={() => ctx.dispatch({ type: 'NEXT' })}
              onBlocked={(r) => {
                ctx.notify(r);
                ctx.announce(r);
              }}
            />
          }
        />
      }
    >
      <div className={styles.cnts}>
        <span className={styles.cnt}>
          {t('rows')}{' '}
          <b>
            <Num>{data.file.rows}</Num>
          </b>
        </span>
        <span className={styles.cnt}>
          {t('cols')}{' '}
          <b>
            <Num>{data.file.columns}</Num>
          </b>
        </span>
        <span className={styles.cnt}>{rich('showing', { n: <Num>{data.previewRows.length}</Num> })}</span>
      </div>
      <div style={{ blockSize: 10 }} />
      {body}
      <div style={{ blockSize: 10 }} />
      <NoteBox icon="info" tone="bl">
        {t('syn_n')}
      </NoteBox>
    </Panel>
  );
}
