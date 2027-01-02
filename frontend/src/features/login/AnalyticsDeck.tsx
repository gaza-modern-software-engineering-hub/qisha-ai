import type { CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import styles from './AnalyticsDeck.module.css';
import { COHORT, KPI, SKILL_SCORES, VISIBLE_SKILL_ROWS } from './syntheticData';

type Vars = CSSProperties & Record<`--${string}`, string | number>;

/** Illustrative cards. All numbers are synthetic and labelled as such; none is a data source. */
export function AnalyticsDeck() {
  const { t } = useTranslation();
  const names = t('login.deck.skills', { returnObjects: true }) as string[];
  const short = t('login.deck.short', { returnObjects: true }) as string[];
  const chartAlt = t('login.deck.chartAlt', {
    items: SKILL_SCORES.map(([before, after], i) =>
      t('login.deck.chartItem', { name: short[i], before, after }),
    ).join(t('login.deck.separator')),
  });

  return (
    <div className={styles.deck} role="group" aria-label={t('login.deck.label')}>
      <article className={`${styles.card} ${styles.c1}`} style={{ '--d': -6, '--t': '.5s' } as Vars}>
        <div className={styles.head}>
          <i aria-hidden="true" />
          <i aria-hidden="true" />
          <i aria-hidden="true" />
          <h3 className={styles.cardTitle}>{t('login.deck.c1Title')}</h3>
          <span className={styles.syn}>{t('login.deck.synthetic')}</span>
        </div>
        <div className={styles.kpis}>
          <div>
            <b className={styles.num}>{KPI.learners}</b>
            <span>{t('login.deck.learners')}</span>
          </div>
          <div>
            <b className={`${styles.num} ${styles.gold}`}>{KPI.medianChange}</b>
            <span>{t('login.deck.medianChange')}</span>
          </div>
          <div>
            <b className={styles.num}>{KPI.complete}</b>
            <span>{t('login.deck.complete')}</span>
          </div>
        </div>
        <div className={styles.legend} aria-hidden="true">
          <span>
            <i />
            {t('login.deck.before')}
          </span>
          <span>
            <i className={styles.after} />
            {t('login.deck.after')}
          </span>
        </div>
        <div className={styles.chart} role="img" aria-label={chartAlt}>
          <div className={styles.yAxis} aria-hidden="true">
            <span>100</span>
            <span>50</span>
            <span>0</span>
          </div>
          <div className={styles.plot} aria-hidden="true">
            {SKILL_SCORES.map(([before, after], i) => {
              const left = `${10 + i * 20}%`;
              return (
                <span key={i}>
                  <span className={styles.group} style={{ left }}>
                    <b className={styles.barBefore} style={{ '--h': `${before}%`, '--k': i } as Vars} />
                    <b className={styles.barAfter} style={{ '--h': `${after}%`, '--k': i } as Vars} />
                  </span>
                  <span className={styles.xLabel} style={{ left }}>
                    {short[i]}
                  </span>
                </span>
              );
            })}
          </div>
        </div>
      </article>

      <article className={`${styles.card} ${styles.c3}`} style={{ '--d': 10, '--t': '.7s' } as Vars}>
        <div className={styles.head}>
          <h3 className={styles.cardTitle}>{t('login.deck.c3Title')}</h3>
        </div>
        <div className={styles.big}>
          {COHORT.median}
          <small>{COHORT.delta}</small>
        </div>
        <div className={styles.sub2}>{t('login.deck.c3Sub')}</div>
        <svg
          className={styles.spark}
          viewBox="0 0 200 58"
          fill="none"
          role="img"
          aria-label={t('login.deck.trendAlt')}
        >
          <defs>
            <linearGradient id="login-spark-fill" x1="0" y1="0" x2="0" y2="1">
              <stop stopColor="#F5C36A" stopOpacity=".4" />
              <stop offset="1" stopColor="#F5C36A" stopOpacity="0" />
            </linearGradient>
          </defs>
          <path
            d="M0 46 L34 40 L68 42 L102 30 L136 26 L170 14 L196 8 V58 H0Z"
            fill="url(#login-spark-fill)"
          />
          <path
            className={styles.line}
            d="M0 46 L34 40 L68 42 L102 30 L136 26 L170 14 L196 8"
            stroke="#F5C36A"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <circle cx="196" cy="8" r="4.5" fill="#F5C36A" stroke="#fff" strokeWidth="2" />
        </svg>
      </article>

      <article className={`${styles.card} ${styles.c2}`} style={{ '--d': 16, '--t': '.9s' } as Vars}>
        <div className={styles.head}>
          <h3 className={styles.cardTitle}>{t('login.deck.c2Title')}</h3>
        </div>
        <ul className={styles.skills}>
          {names.slice(0, VISIBLE_SKILL_ROWS).map((name, i) => {
            const [before, after] = SKILL_SCORES[i];
            return (
              <li key={name}>
                <span>
                  {name}
                  <span className={styles.srOnly}>
                    {' '}
                    {t('login.deck.skillAlt', { from: before, to: after, delta: after - before })}
                  </span>
                </span>
                <span className={styles.track} aria-hidden="true">
                  <u style={{ '--bf': `${before}%` } as Vars} />
                  <i style={{ '--af': `${after}%`, '--k': i } as Vars} />
                </span>
                <b aria-hidden="true">+{after - before}</b>
              </li>
            );
          })}
        </ul>
      </article>
    </div>
  );
}
