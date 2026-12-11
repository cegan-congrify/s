-- DuckDB query, run against `txn_df` (BlocklistData.txn): one row per
-- fraud_type, var_value, payment_date and dispute_date (NULL for non-fraud).
-- Every fraud_type is calculated independently: it's part of every partition and join below.
-- Parameters: $trailing_days (int[]), $prior_strength (double)
--
-- The score on day d only uses what was known on day d:
--   * payments made in the trailing_days days before d (up to yesterday)
--   * of those, the ones whose fraud dispute arrived before d
-- num_payments / num_fraud on a row are the payments made that day and how many turned out to
-- be fraud (as of now): what a block on that day acts on.
--
-- Disputes on recent payments may not have arrived yet, so trailing rates are "known so far":
-- biased low, but alike for every var_value, so the ranking holds. Use a lookback longer than
-- the typical dispute lag, or few chargebacks are counted at all.
--
-- block_score: the running max of var_shrunk_fraud_rate up to and including this row. Blocks are
-- one-way, so a var_value is blocked on a day for threshold t exactly when block_score >= t.
--
-- Everything is in the target's units: target_payments / target_fraud are payment counts or EUR
-- (see BlocklistData.TARGETS), and so are the trailing sums below. $prior_strength is in
-- pseudo-payments (estimate_prior.sql runs on counts); it's turned into target units at the
-- merchant's average target per payment, which is exactly 1 for the "number" target.
--
-- Rows: each var_value gets rows only on the days its score can rise. payment_date on a row is
-- the day it's scored for, which isn't always a day with payments (num_payments = 0 then):
--   * payment days        (they carry the payments and frauds)
--   * payment day + 1     (that day's payments enter the trailing window)
--   * dispute day + 1     (the fraud becomes known)
-- The score also falls when payments leave the window; those days are skipped, as a fall never
-- changes a one-way block.

with lookbacks as (

    select unnest($trailing_days::int[]) as trailing_days

) , txn as (

    select  fraud_type
        ,   var_value
        ,   payment_date::date  as payment_date
        ,   dispute_date::date  as dispute_date
        ,   num_payments                    -- only to put the prior in target units
        ,   coalesce(target_payments, 0)    as target_payments
        ,   coalesce(target_fraud, 0)       as target_fraud
    from txn_df
    where var_value is not null

) , days as (

    select  fraud_type
        ,   var_value
        ,   payment_date
        ,   sum(num_payments)       as num_payments
        ,   sum(target_payments)    as target_payments
        ,   sum(target_fraud)       as target_fraud
    from (
        select fraud_type, var_value, payment_date, num_payments, target_payments, target_fraud from txn
            union all
        select fraud_type, var_value, payment_date + 1, 0, 0, 0 from txn
            union all
        select fraud_type, var_value, dispute_date + 1, 0, 0, 0 from txn where dispute_date is not null
    )
    where payment_date <= (select max(payment_date) from txn)
    group by 1, 2, 3

) , grid as (

    select d.*, l.trailing_days
    from days as d
    cross join lookbacks as l

) , frauds as (

    -- the few rows with fraud, joined on their dispute date below
    select fraud_type, var_value, payment_date, dispute_date, target_fraud
    from txn
    where target_fraud > 0

) , var_known_fraud as (

    select  g.fraud_type
        ,   g.var_value
        ,   g.payment_date
        ,   g.trailing_days
        ,   sum(f.target_fraud)     as known_fraud
    from grid as g
    inner join frauds as f
        on  f.fraud_type = g.fraud_type
        and f.var_value = g.var_value
        and f.payment_date >= g.payment_date - g.trailing_days
        and f.payment_date <  g.payment_date
        and f.dispute_date <  g.payment_date
    group by 1, 2, 3, 4

) , merchant_days as (

    -- every payment day is in grid, so these are the merchant's daily totals
    select  fraud_type
        ,   payment_date
        ,   trailing_days
        ,   sum(num_payments)       as num_payments
        ,   sum(target_payments)    as target_payments
    from grid
    group by 1, 2, 3

) , merchant_known_fraud as (

    select  m.fraud_type
        ,   m.payment_date
        ,   m.trailing_days
        ,   sum(f.target_fraud)     as all_trailing_fraud
    from merchant_days as m
    inner join frauds as f
        on  f.fraud_type = m.fraud_type
        and f.payment_date >= m.payment_date - m.trailing_days
        and f.payment_date <  m.payment_date
        and f.dispute_date <  m.payment_date
    group by 1, 2, 3

) , merchant as (

    select  m.fraud_type
        ,   m.payment_date
        ,   m.trailing_days
        ,   sum(m.num_payments) over all_trail          as all_trailing_num_payments
        ,   sum(m.target_payments) over all_trail       as all_trailing_payments
        ,   coalesce(k.all_trailing_fraud, 0)           as all_trailing_fraud
        -- the prior's pseudo-payments in target units (1 per payment for "number")
        ,   $prior_strength * coalesce(all_trailing_payments / nullif(all_trailing_num_payments, 0), 0) as prior
    from merchant_days as m
    left join merchant_known_fraud as k using (fraud_type, payment_date, trailing_days)
    window all_trail as (
        partition by m.fraud_type, m.trailing_days
        order by m.payment_date
        range between to_days(m.trailing_days::int) preceding and interval 1 day preceding
    )

) , rates as (

    select  g.fraud_type
        ,   g.var_value
        ,   g.payment_date
        ,   g.trailing_days
        ,   g.target_payments
        ,   g.target_fraud

        -- trailing: the trailing_days days before this date, up to yesterday (excludes this date)
        ,   coalesce(sum(g.target_payments) over var_trail, 0) as var_trailing_payments
        ,   m.all_trailing_payments
        ,   coalesce(k.known_fraud, 0)                          as var_trailing_fraud
        ,   m.all_trailing_fraud
        ,   case when var_trailing_payments = 0 then 0 else var_trailing_fraud / var_trailing_payments end as var_trailing_fraud_rate
        ,   case when coalesce(m.all_trailing_payments, 0) = 0 then 0
                 else m.all_trailing_fraud / m.all_trailing_payments end                                as all_trailing_fraud_rate

        ,   (var_trailing_fraud + m.prior * all_trailing_fraud_rate)
                / nullif(var_trailing_payments + m.prior, 0)   as var_shrunk_fraud_rate

    from grid as g
    left join var_known_fraud as k using (fraud_type, var_value, payment_date, trailing_days)
    left join merchant as m using (fraud_type, payment_date, trailing_days)
    window var_trail as (
        partition by g.fraud_type, g.var_value, g.trailing_days
        order by g.payment_date
        range between to_days(g.trailing_days::int) preceding and interval 1 day preceding
    )

)

select  *
    ,   max(var_shrunk_fraud_rate) over (
            partition by fraud_type, var_value, trailing_days
            order by payment_date
            rows between unbounded preceding and current row
        )                                           as block_score
from rates
order by fraud_type, payment_date, var_value
