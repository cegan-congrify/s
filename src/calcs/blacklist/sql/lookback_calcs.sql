-- DuckDB query, run against the `df` table registered by BlackListBase._black_list_df.
-- `df` is already aggregated to one row per fraud_type, var_value and day (see ext_df).
-- Every fraud_type is calculated independently: it's part of every partition below.
-- `var_value` is the field being assessed (e.g. var), aliased in each subclass's ext_df.
-- Parameters: $trailing_days (int[]), $prior_strength (double)
--
-- block_score: the running max of var_shrunk_fraud_rate up to and including this row. Blocks are
-- one-way, so a var_value is blocked on a day for threshold t exactly when block_score >= t. It
-- includes the non-payment rows below, as a breach on one of those days still blocks.
--
-- Instead of a row for every calendar day, each var_value gets rows only on the days its
-- result can change. Between those days the trailing rate and has_full_window are constant,
-- so blocks start on exactly the same days as with a full daily backfill:
--   * payment days                 (they carry the payments and frauds)
--   * payment day + 1              (that day's payments enter the trailing window)
--   * payment day + trailing_days + 1  (they leave it)
--   * first payment + trailing_days    (has_full_window turns true)

with lookbacks as (

    select unnest($trailing_days::int[]) as trailing_days

) , days as (

    select  fraud_type
        ,   var_value
        ,   processed_on_date::date as processed_on_date
        ,   num_payments
        ,   num_fraud
    from df
    where var_value is not null

) , events as (

    select  d.fraud_type, d.var_value, d.processed_on_date, l.trailing_days, d.num_payments, d.num_fraud
    from days as d cross join lookbacks as l

    union all

    select  d.fraud_type, d.var_value, d.processed_on_date + 1, l.trailing_days, 0, 0
    from days as d cross join lookbacks as l

    union all

    select  d.fraud_type, d.var_value, d.processed_on_date + (l.trailing_days + 1), l.trailing_days, 0, 0
    from days as d cross join lookbacks as l

    union all

    select  d.fraud_type, d.var_value, min(d.processed_on_date) + l.trailing_days, l.trailing_days, 0, 0
    from days as d cross join lookbacks as l
    group by d.fraud_type, d.var_value, l.trailing_days

) , filled as (

    -- one row per fraud_type, var_value, day and lookback, up to the last date in the data
    select  fraud_type
        ,   var_value
        ,   processed_on_date
        ,   trailing_days
        ,   sum(num_payments) as num_payments
        ,   sum(num_fraud)    as num_fraud
    from events
    where processed_on_date <= (select max(processed_on_date) from days)
    group by 1, 2, 3, 4

) , rates as (

select  fraud_type
    ,   var_value
    ,   processed_on_date

    ,   trailing_days

    ,   num_payments
    ,   num_fraud

    -- trailing: the trailing_days days before this date, up to yesterday (excludes this date)
    ,   sum(num_payments) over var_trail            as var_trailing_payments
    ,   sum(num_payments) over all_trail            as all_trailing_payments
    ,   sum(num_fraud) over var_trail               as var_trailing_fraud
    ,   sum(num_fraud) over all_trail               as all_trailing_fraud
    ,   case when var_trailing_payments = 0 then 0 else var_trailing_fraud / var_trailing_payments end as var_trailing_fraud_rate
    ,   case when all_trailing_payments = 0 then 0 else all_trailing_fraud / all_trailing_payments end as all_trailing_fraud_rate

    ,   (coalesce(var_trailing_fraud, 0) + $prior_strength * all_trailing_fraud_rate)
            / nullif(coalesce(var_trailing_payments, 0) + $prior_strength, 0)   as var_shrunk_fraud_rate

    -- true once this var_value has trailing_days days of history. Before that its trailing
    -- rate comes from a partial window, so apply_blacklist.sql won't let it trigger a block.
    -- The rows are still kept so their payments and frauds count in the totals.
    -- ,   processed_on_date >= min(processed_on_date) over (partition by fraud_type, var_value, trailing_days)
    --                          + to_days(trailing_days::int)  as has_full_window

from filled
window
    var_trail as (
        partition by fraud_type, var_value, trailing_days
        order by processed_on_date
        range between to_days(trailing_days::int) preceding and interval 1 day preceding
    ),
    all_trail as (
        partition by fraud_type, trailing_days
        order by processed_on_date
        range between to_days(trailing_days::int) preceding and interval 1 day preceding
    )

)

select  *
    ,   max(var_shrunk_fraud_rate) over (
            partition by fraud_type, var_value, trailing_days
            order by processed_on_date
            rows between unbounded preceding and current row
        )                                           as block_score
from rates
order by fraud_type, processed_on_date, var_value
