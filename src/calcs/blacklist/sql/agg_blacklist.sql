-- DuckDB query, run against `table_df` (the output of apply_blacklist_fraud_rate.sql or
-- apply_blacklist_fraud_score.sql).
-- Sums the blacklist results by {groupby_cols} and calculates the fraud rates.
-- {groupby_cols} is filled in from Python with str.format: one or more column names,
-- comma separated (e.g. payment_date, or trailing_days, fraud_rate_threshold).

select  {groupby_cols}
    ,   sum(num_fraud) / sum(num_payments)                          as fraud_rate
    ,   sum(num_fraud_post_block) / sum(num_payments_post_block)    as fraud_rate_post_block
    ,   sum(num_fraud_prevented)                                    as num_fraud_prevented
    ,   sum(num_approved_payments_prevented)                        as num_approved_payments_prevented
    
    --
    ,   sum(num_fraud_prevented) / sum(num_fraud)                   as fraud_prevention_rate -- (recall)
    ,   sum(num_approved_payments_prevented)
            / sum(num_payments - num_fraud)                         as approval_loss_rate

from table_df
group by all
order by all
