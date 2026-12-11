-- DuckDB query, run against `table_df` (the output of apply_blacklist_fraud_rate.sql or
-- apply_blacklist_fraud_score.sql).
-- Sums the blacklist results by {groupby_cols} and calculates the fraud rates, in the target's
-- units (payment counts or EUR).
-- {groupby_cols} is filled in from Python with str.format: one or more column names,
-- comma separated (e.g. payment_date, or trailing_days, fraud_rate_threshold).

select  {groupby_cols}
    ,   sum(target_fraud) / sum(target_payments)                    as fraud_rate
    ,   sum(fraud_post_block) / sum(payments_post_block)            as fraud_rate_post_block
    ,   sum(fraud_prevented)                                        as fraud_prevented
    ,   sum(approved_payments_prevented)                            as approved_payments_prevented

    --
    ,   sum(fraud_prevented) / sum(target_fraud)                    as fraud_prevention_rate -- (recall)
    ,   sum(approved_payments_prevented)
            / sum(target_payments - target_fraud)                   as approval_loss_rate

from table_df
group by all
order by all
