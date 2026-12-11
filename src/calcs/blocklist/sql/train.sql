-- DuckDB query, run against `table_df`: payment-day rows of lookback_calcs.sql for one sample
-- (Train / Validation / Out-of-Time), with target_payments, target_fraud and block_score.
-- Weighted by the target: payment counts, or EUR (fraud EUR prevented vs approved EUR lost).
--
-- Threshold-free curve of the one-way blocklist at payment level. A payment is blocked at
-- threshold t when its var_value's block_score (running max of the shrunk rate) is >= t, so
-- sweeping t from high to low is the same as sorting payments by block_score descending.
-- One point per distinct block_score:
--     x = approval_loss_rate     share of approved payments blocked
--     y = fraud_prevention_rate  share of fraud blocked
-- Payments with no score yet (NULL) come last: no threshold blocks them, the curve ends at (1, 1).

with by_score as (

    select  fraud_type
        ,   trailing_days
        ,   block_score
        ,   sum(target_fraud)                       as num_fraud
        ,   sum(target_payments - target_fraud)     as num_good
    from table_df
    group by 1, 2, 3

) , cum as (

    select  *
        ,   sum(num_fraud) over r   as cum_fraud
        ,   sum(num_good)  over r   as cum_good
        ,   sum(num_fraud) over p   as tot_fraud
        ,   sum(num_good)  over p   as tot_good
        ,   row_number()   over r   as point
    from by_score
    window
        p as (partition by fraud_type, trailing_days),
        r as (partition by fraud_type, trailing_days
            order by block_score desc nulls last
            rows between unbounded preceding and current row)

)

select  fraud_type
    ,   trailing_days
    ,   point
    ,   block_score
    ,   cum_fraud / tot_fraud   as fraud_prevention_rate
    ,   cum_good  / tot_good    as approval_loss_rate
from cum
-- the curve is undefined without both fraud and approved payments
where tot_fraud > 0 and tot_good > 0
order by 1, 2, 3
