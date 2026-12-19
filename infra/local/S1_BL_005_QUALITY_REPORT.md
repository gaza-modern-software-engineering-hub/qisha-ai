# S1-BL-005 quality report
S1 aggregate projection (REC5-M01/REC6-M01): improvement/gap/context
after disclosure; E/K/V/A only in denominators (CountCell, floor 5,
withheld state-only); ratio metrics withheld when numerator or
denominator cell is withheld (no exact reconstruction of a withheld
count); E-V only when both release and the difference itself meets
the floor; unavailable never 0; exact + server-rounded sign-aware
half-up display (-1.005 -> -1.01); AR/EN numeric parity;
pair/evidence coverages separate. No export/demographics/causal story.
REC6-M01 hold: a functional status encoding a withheld cell
(RAW_UNITS_ONLY/NO_APPROVED_TARGET/V_ZERO force V=A=0; E_ZERO forces
E/K/V/A; K_ZERO/A_ZERO force their cell; unknown statuses unproved)
or a related metric pattern signalling a definitional zero while V
or A is withheld (released raw improvement, unavailable pp despite
released K, unavailable evidence coverage despite released E/V,
unavailable mean post/gap despite released V) holds the whole
containing aggregate projection (every slot {"state": "withheld"})
rather than emitting a different status or partial release.
Definitional zeros are not exempt. Internal engine values are
unchanged; the separately authorized own-access context is a
different surface, not governed or widened here.
S2-COMPLETE-BL-005 before BL-011: full completeness display proof.
HTTP API-M-02/03/04 binding and M11 history-aware proof follow the
metrics surface gate (BL-027); not claimed here.
