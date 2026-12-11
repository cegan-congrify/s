-- DuckDB query, run against `black_list_df` (BlackListModel.base_data, with fraud_score).
-- Parameters: $fraud_score_thresholds (double[])

with thresholds as (

    select unnest($fraud_score_thresholds::double[]) as fraud_score_threshold

) , flagged as (

    -- one copy of every row per threshold
    select  bl.*
        ,   t.fraud_score_threshold
        ,   coalesce(
                fraud_score < t.fraud_score_threshold
            ,   false
            ) as breached
    from black_list_df as bl
    cross join thresholds as t

) , blocks as (

    -- the first day each var_value breached: it's blocked from then on
    select  var_value
        ,   trailing_days
        ,   fraud_score_threshold
        ,   min(payment_date) as blocked_from
    from flagged
    where breached
    group by 1, 2, 3

)

select  f.*
    ,   b.blocked_from
    ,   coalesce(f.payment_date >= b.blocked_from, false)              as is_blocked
    
    -- in the target's units (payment counts or EUR)
    ,   case when is_blocked then 0 else f.target_payments end              as payments_post_block
    ,   case when is_blocked then 0 else f.target_fraud end                 as fraud_post_block
    ,   payments_post_block - fraud_post_block                              as approved_payments_post_block

    ,   f.target_fraud - fraud_post_block                                   as fraud_prevented
    ,   f.target_payments - payments_post_block                             as payments_prevented
    ,   payments_prevented - fraud_prevented                                as approved_payments_prevented

from flagged as f
left join blocks as b using (var_value, trailing_days, fraud_score_threshold)
order by f.payment_date, f.var_value
