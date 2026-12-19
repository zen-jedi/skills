# P13.U20 — Separate assisted attempts and measure repeat success and reviewer costs

Approved 2026-12-19.

Schema 1.0 accepts optional boolean assisted, nonnegative integer false_stops, human_requests and reviewer_tokens, and finite nonnegative reviewer_wall_seconds. Reject mistyped values at record time. Preserve legacy rows, digests and verdicts when the new fields and gates are absent. Count every attempt towards the preregistered sequence, including assisted attempts.

Compute pass_rate and its 95% Wilson interval over unaided attempts only. A cell that omits assisted throughout keeps historical pass semantics. An explicitly assisted-only cell has no measured pass rate. Incomplete passed or assisted data cannot shrink a denominator. assisted_rate is the explicitly assisted fraction of all attempts. It is unmeasured if any flag is missing, including an entirely legacy cell. all_repeats_rate counts successful task groups over all groups. A group succeeds only if every attempt passed unaided. With no task_id on any attempt use one global group. Partial task IDs leave this metric unmeasured. Both new rates have Wilson intervals using their own denominators.

Sum false_stops and human_requests. Divide all reviewer tokens including failed attempts by the number of all passed attempts (including assisted passes) as in tokens_per_pass. Zero passes leave cost unmeasured. Record reviewer wall time without a new latency gate. Default all_repeats_rate to min. Default assisted_rate, false_stops, human_requests and reviewer_tokens_per_pass to max. Rate thresholds stay within [0,1]. A requested but undefined metric gives a null gate and metric_not_measured with exit 4. Missing attempt numbers still take precedence with exit 3. Other P13.U3 metrics retain their definitions.
