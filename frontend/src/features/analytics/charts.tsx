import {
  Num,
  SampleBadge,
  DataTable,
  Delta,
  fmt1,
  signed1,
  useAn,
  usePairs,
  styles,
  type ColumnGroup,
} from './ui';
import type { Aggregate } from './metrics';
import { MIN_PAIRS, sampleState } from './metrics';
import { TIcon } from '../training/icons';

/** Builds one pre/post column group from an aggregate (pairs only, so both bars describe the same people). */
export function usePrePostGroup() {
  const t = useAn();
  const pl = usePairs();
  return (key: string, name: string, a: Aggregate): ColumnGroup => {
    const state = sampleState(a.pairs);
    const none = state === 'none';
    const rows: [string, string | number][] = [
      [t('pre'), none ? '—' : fmt1(a.preAvg)],
      [t('post'), none ? '—' : fmt1(a.postAvg)],
      [t('th_chg'), none ? '—' : signed1(a.change)],
      [t('th_pairs'), a.pairs],
    ];
    return {
      key,
      label: name,
      sub: pl(a.pairs),
      state,
      flag:
        state === 'small' ? (
          <span className={styles.flag}>
            <TIcon name="warn" />
            {t('lowF', { n: a.pairs })}
          </span>
        ) : undefined,
      series: none
        ? [
            { v: null, tone: 'pre' },
            { v: null, tone: 'post' },
          ]
        : [
            { v: a.preAvg, tone: 'pre' },
            { v: a.postAvg, tone: 'post' },
          ],
      aria: `${name} — ${t('pre')} ${none ? '—' : fmt1(a.preAvg)}, ${t('post')} ${none ? '—' : fmt1(a.postAvg)}, ${pl(a.pairs)}`,
      tip: { head: name, rows, foot: state === 'small' ? t('lowT', { min: MIN_PAIRS }) : t('nc') },
    };
  };
}

/** The table alternative of a pre/post chart. */
export function PrePostTable({
  caption,
  firstHead,
  groups,
}: {
  caption: string;
  firstHead: string;
  groups: { id: string; name: string; agg: Aggregate }[];
}) {
  const t = useAn();
  return (
    <DataTable
      caption={`${caption} — ${t('syn_fx')}`}
      heads={[firstHead, t('th_pairs'), t('th_pre'), t('th_post'), t('th_chg')]}
      numeric={[2, 3]}
      rows={groups.map((g) => [
        g.name,
        <SampleBadge key="n" pairs={g.agg.pairs} />,
        g.agg.pairs ? <Num key="a">{fmt1(g.agg.preAvg)}</Num> : '—',
        g.agg.pairs ? <Num key="b">{fmt1(g.agg.postAvg)}</Num> : '—',
        <Delta key="d" v={g.agg.pairs ? g.agg.change : null} detail />,
      ])}
    />
  );
}
