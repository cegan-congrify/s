-- DuckDB query, run against `rates` (the output of fraud_rate_escalation.sql).
-- Parameters: $fraud_rate_threshold (double), $n_payments_lower_bound (int)

with flagged as (

    select  *
        ,   coalesce(
                var_fraud_rate >= $fraud_rate_threshold
                and var_payments >= $n_payments_lower_bound
                and has_full_window
            ,   false
            ) as breached
    from black_list_df

) , blocks as (

    -- the first day each var_value breached: it's blocked from then on
    select  var_value
        ,   min(processed_on_date) as blocked_from
    from flagged
    where breached
    group by 1

)

select  f.*
    ,   $fraud_rate_threshold :: double as fraud_rate_threshold
    ,   b.blocked_from
    ,   coalesce(f.processed_on_date >= b.blocked_from, false)   as is_blocked
    ,   case when is_blocked then 0 else f.num_approved_payments   end   as num_approved_payments_post_block
    ,   case when is_blocked then 0 else f.num_hard_fraud end   as num_hard_fraud_post_block
    ,   num_hard_fraud - num_hard_fraud_post_block as num_hard_fraud_prevented
    ,   num_approved_payments - num_approved_payments_post_block as num_approved_payments_prevented

from flagged as f
left join blocks as b using (var_value)
order by f.processed_on_date, f.var_value
