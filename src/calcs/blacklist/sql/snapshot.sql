-- DuckDB query, run against `txn_df` (BlacklistData.txn): one row per fraud_type, var_value,
-- payment_date and dispute_date (NULL for non-fraud).
-- Parameters: $as_of (date), $lookback_days (int), $prior_strength (double)
--
-- Every var_value's trailing rates as of one day: the daily scores the merchant sees.
-- The same rule as a row of lookback_calcs.sql on that day: payments made in the
-- $lookback_days days before $as_of (up to the day before), counting a payment as fraud only if
-- its dispute arrived before $as_of, shrunk toward the merchant's rate over the same window.
-- Unlike lookback_calcs.sql it covers every var_value with payments in the window, not only
-- those with a row on that day.

with w as (

    select  *
    from txn_df
    where var_value is not null
        and payment_date::date >= $as_of::date - $lookback_days::int
        and payment_date::date <  $as_of::date

) , var as (

    select  fraud_type
        ,   var_value
        ,   sum(num_payments)                                                       as var_trailing_payments
        ,   coalesce(sum(num_fraud) filter (where dispute_date::date < $as_of::date), 0) as var_trailing_fraud
    from w
    group by 1, 2

) , merchant as (

    select  fraud_type
        ,   sum(num_payments)                                                       as all_trailing_payments
        ,   coalesce(sum(num_fraud) filter (where dispute_date::date < $as_of::date), 0) as all_trailing_fraud
    from w
    group by 1

)

select  v.fraud_type
    ,   v.var_value
    ,   $as_of::date                                    as as_of_date
    ,   $lookback_days::int                             as trailing_days
    ,   v.var_trailing_payments
    ,   m.all_trailing_payments
    ,   v.var_trailing_fraud
    ,   m.all_trailing_fraud
    ,   case when v.var_trailing_payments = 0 then 0
             else v.var_trailing_fraud / v.var_trailing_payments end      as var_trailing_fraud_rate
    ,   case when m.all_trailing_payments = 0 then 0
             else m.all_trailing_fraud / m.all_trailing_payments end      as all_trailing_fraud_rate
    ,   (v.var_trailing_fraud + $prior_strength * all_trailing_fraud_rate)
            / nullif(v.var_trailing_payments + $prior_strength, 0)        as var_shrunk_fraud_rate
from var as v
inner join merchant as m using (fraud_type)
order by v.fraud_type, v.var_value
