import { useId } from 'react';
import type { StepContext } from '../context';
import { Num, useRich, useT } from '../i18nRich';
import { ImportIcon } from '../icons';
import { BackButton, Footer, NextButton, Panel } from '../parts/Panel';
import { NoteBox, SkeletonRows, StateBox } from '../parts/StateBox';
import { continueBlockedReason, mappedCount } from '../wizard';
import type { DestinationId, MappingValue } from '../types';
import styles from '../DataImport.module.css';

function Ring({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const gradId = useId();
  const total = ctx.data.columns.length;
  const mapped = mappedCount(ctx.state.mapping);
  const C = 2 * Math.PI * 46;
  return (
    <div className={styles.ring} role="group" aria-label={t('m_comp')}>
      <div className={styles.box}>
        <svg className={styles.rg} viewBox="0 0 112 112" aria-hidden="true">
          <defs>
            <linearGradient id={gradId} x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stopColor="#F5C36A" />
              <stop offset="1" stopColor="#2F4A99" />
            </linearGradient>
          </defs>
          <circle className={styles.rc} cx="56" cy="56" r="46" fill="none" strokeWidth="10" />
          <circle
            className={styles.rf}
            cx="56"
            cy="56"
            r="46"
            fill="none"
            strokeWidth="10"
            strokeLinecap="round"
            strokeDasharray={C.toFixed(1)}
            strokeDashoffset={(C * (1 - mapped / total)).toFixed(1)}
            style={{ stroke: `url(#${gradId})` }}
          />
        </svg>
        <div className={styles.val}>
          <Num>
            {mapped}/{total}
          </Num>
        </div>
      </div>
      <div style={{ fontSize: 13, fontWeight: 700 }}>{t('m_comp')}</div>
      <div style={{ fontSize: 12, color: 'var(--m)' }}>
        {mapped === total ? (
          t('rm_all')
        ) : (
          <>
            <Num>{mapped}</Num> {t('m_of')} <Num>{total}</Num> {t('m_mapped')}
          </>
        )}
      </div>
    </div>
  );
}

export function MappingStep({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const rich = useRich();
  const { data, state, preview, dispatch } = ctx;
  const total = data.columns.length;
  const reason = continueBlockedReason(state, preview);
  const replace = () => {
    ctx.resetPreview();
    dispatch({ type: 'REMOVE_FILE', data });
  };
  const announceCount = (mapping: readonly MappingValue[]) =>
    ctx.announce(`${t('m_comp')}: ${mappedCount(mapping)}/${total}`);

  const setMapping = (column: number, value: MappingValue) => {
    const next = state.mapping.slice();
    next[column] = value;
    dispatch({ type: 'SET_MAPPING', column, value });
    announceCount(next);
  };

  let body;
  if (preview === 'loading') body = <SkeletonRows rows={6} height={56} />;
  else if (preview === 'empty')
    body = <StateBox kind="empty" prefix="e3" onRetry={ctx.resetPreview} onReplace={replace} />;
  else if (preview === 'failure')
    body = <StateBox kind="failure" prefix="f3" onRetry={ctx.resetPreview} onReplace={replace} />;
  else {
    body = (
      <div className={styles.g3}>
        <div className={styles.ml}>
          <div className={styles.mh} aria-hidden="true">
            <span>{t('m_h1')}</span>
            <span />
            <span>{t('m_h2')}</span>
            <span>{t('m_h3')}</span>
          </div>
          {data.columns.map((col, i) => {
            const value = state.mapping[i];
            const ok = Boolean(value);
            const suggested = !state.touched[i] && col.suggestion !== null && value === col.suggestion;
            const usedElsewhere = new Set(state.mapping.filter((m, k) => m && k !== i));
            const samples = col.samples.filter(Boolean);
            return (
              <div key={col.letter} className={`${styles.mr} ${ok ? styles.ok : styles.no}`}>
                <div>
                  <div className={styles.sn}>
                    <span className={styles.lt} aria-hidden="true">
                      {col.letter}
                    </span>
                    {col.name}
                    {suggested && (
                      <span className={`${styles.chip} ${styles.sg}`} title={t('m_sg_t')}>
                        {t('m_sg')}
                      </span>
                    )}
                  </div>
                  <div className={styles.sv} role="group" aria-label={t('m_samples')}>
                    {samples.map((v, k) => (
                      <span key={k}>{v}</span>
                    ))}
                    <span className={styles.more}>
                      {rich('m_more', { n: data.file.rows - samples.length })}
                    </span>
                  </div>
                </div>
                <span className={styles.ar} aria-hidden="true">
                  <ImportIcon name="arrow" />
                </span>
                <div className={styles.ds}>
                  <select
                    value={value}
                    aria-label={t('m_dest', { x: col.name })}
                    onChange={(e) => setMapping(i, e.target.value as MappingValue)}
                  >
                    <option value="">{t('m_sel')}</option>
                    {data.destinations.map((d: DestinationId) => {
                      const used = usedElsewhere.has(d);
                      return (
                        <option key={d} value={d} disabled={used}>
                          {t(`d_${d}`)}
                          {used ? ` (${t('m_inuse')})` : ''}
                        </option>
                      );
                    })}
                  </select>
                  <ImportIcon name="down" />
                </div>
                <span className={`${styles.st} ${styles.stc} ${ok ? styles.ok : styles.no}`}>
                  <ImportIcon name={ok ? 'check' : 'warn'} />
                  {ok ? t('m_ok') : t('m_no')}
                </span>
              </div>
            );
          })}
        </div>
        <aside className={styles.miniC}>
          <Ring ctx={ctx} />
          <div
            style={{
              display: 'flex',
              gap: 8,
              justifyContent: 'center',
              marginBlockStart: 12,
              flexWrap: 'wrap',
            }}
          >
            <button
              type="button"
              className={`${styles.bt} ${styles.gh} ${styles.sm}`}
              onClick={() => {
                dispatch({ type: 'RESET_SUGGESTIONS', data });
                announceCount(data.columns.map((c) => c.suggestion ?? ''));
              }}
            >
              {t('m_sug')}
            </button>
            <button
              type="button"
              className={`${styles.bt} ${styles.tx} ${styles.sm}`}
              onClick={() => {
                dispatch({ type: 'CLEAR_MAPPING', columns: total });
                announceCount([]);
              }}
            >
              {t('m_clr')}
            </button>
          </div>
          <h3 style={{ marginBlockStart: 16 }}>{t('m_fields')}</h3>
          <div className={styles.flList}>
            {data.destinations.map((d) => (
              <span key={d}>{t(`d_${d}`)}</span>
            ))}
          </div>
          <div style={{ marginBlockStart: 12 }}>
            <NoteBox icon="info">{t('m_note')}</NoteBox>
          </div>
        </aside>
      </div>
    );
  }
  return (
    <Panel
      titleKey="m"
      footer={
        <Footer
          left={<BackButton onClick={() => dispatch({ type: 'BACK' })} />}
          right={
            <NextButton
              reasonKey={reason}
              onActivate={() => dispatch({ type: 'NEXT' })}
              onBlocked={(r) => {
                ctx.notify(r);
                ctx.announce(r);
              }}
            />
          }
        />
      }
    >
      {body}
    </Panel>
  );
}
