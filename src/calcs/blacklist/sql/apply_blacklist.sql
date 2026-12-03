-- DuckDB query, run against `rates` (the output of fraud_rate_escalation.sql).
-- Parameters: $fraud_rate_thresholds (double[]), $n_payments_lower_bound (int)

with thresholds as (

    select unnest($fraud_rate_thresholds::double[]) as fraud_rate_threshold

) , flagged as (

    -- one copy of every row per threshold
    select  bl.*
        ,   t.fraud_rate_threshold
        ,   coalesce(
                var_fraud_rate >= t.fraud_rate_threshold
                and var_payments >= $n_payments_lower_bound
                and has_full_window
            ,   false
            ) as breached
    from black_list_df as bl
    cross join thresholds as t

) , blocks as (

    -- the first day each var_value breached: it's blocked from then on
    select  var_value
        ,   trailing_days
        ,   fraud_rate_threshold
        ,   min(processed_on_date) as blocked_from
    from flagged
    where breached
    group by 1, 2, 3

)

select  f.*
    ,   b.blocked_from
    ,   coalesce(f.processed_on_date >= b.blocked_from, false)              as is_blocked
    
    ,   case when is_blocked then 0 else f.num_payments   end               as num_payments_post_block
    ,   case when is_blocked then 0 else f.num_fraud end                    as num_fraud_post_block
    ,   num_payments_post_block - num_fraud_post_block                      as num_approved_payments_post_block

    ,   num_fraud - num_fraud_post_block                                    as num_fraud_prevented
    ,   num_payments - num_payments_post_block                              as num_payments_prevented
    ,   num_payments_prevented - num_fraud_prevented                        as num_approved_payments_prevented

from flagged as f
left join blocks as b using (var_value, trailing_days, fraud_rate_threshold)
order by f.processed_on_date, f.var_value
