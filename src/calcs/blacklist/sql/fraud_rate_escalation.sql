-- DuckDB query, run against the `df` table registered by BlackListBase._black_list_df.
-- `var_value` is the field being assessed (e.g. var), aliased in each subclass's ext_df.
-- Parameters: $trailing_days (int)

with daily as (

    select  var_value
        ,   date(processed_on_utc) as processed_on_date
        ,   count(*)               as num_payments
        ,   sum(hard_fraud)        as num_hard_fraud
        ,   sum(approved)          as num_approved_payments
    from df
    where var_value is not null
    group by 1, 2

) , calendar as (

    -- one row per var_value for every day from its first payment to the last date in the data
    select  var_value
        ,   unnest(generate_series(
                min(processed_on_date)
            ,   (select max(processed_on_date) from daily)
            ,   interval 1 day
            ))::date as processed_on_date
    from daily
    group by 1

) , filled as (

    select  cal.var_value
        ,   cal.processed_on_date
        ,   coalesce(d.num_payments, 0)   as num_payments
        ,   coalesce(d.num_hard_fraud, 0) as num_hard_fraud
        ,   coalesce(d.num_approved_payments, 0) as num_approved_payments
    from calendar as cal
    left join daily as d
        on  cal.var_value = d.var_value
        and cal.processed_on_date = d.processed_on_date

)

select  var_value
    ,   processed_on_date

    ,   $trailing_days :: int as trailing_days

    ,   num_payments
    ,   num_hard_fraud
    ,   num_approved_payments

    -- trailing: the $trailing_days days before this date, up to yesterday (excludes this date)
    ,   sum(num_payments) over var_trail            as var_payments
    ,   sum(num_payments) over all_trail            as all_payments
    ,   sum(num_hard_fraud) over var_trail          as var_hard_fraud
    ,   sum(num_hard_fraud) over all_trail          as all_hard_fraud
    ,   case when var_payments = 0 then 0 else var_hard_fraud / var_payments end as var_fraud_rate
    ,   case when all_payments = 0 then 0 else all_hard_fraud / all_payments end as all_fraud_rate
    ,   case when var_hard_fraud = 0 then 0 else var_fraud_rate / all_fraud_rate end as fraud_rate_multiplier

    -- true once this var_value has $trailing_days days of history. Before that its trailing
    -- rate comes from a partial window, so apply_blacklist.sql won't let it trigger a block.
    -- The rows are still kept so their payments and frauds count in the totals.
    ,   processed_on_date >= min(processed_on_date) over (partition by var_value)
                             + to_days($trailing_days::int)  as has_full_window

from filled
window
    var_trail as (
        partition by var_value
        order by processed_on_date
        range between to_days($trailing_days::int) preceding and interval 1 day preceding
    ),
    all_trail as (
        order by processed_on_date
        range between to_days($trailing_days::int) preceding and interval 1 day preceding
    )

order by processed_on_date, var_value
