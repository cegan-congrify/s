-- DuckDB query, run against `df` (BlocklistData.daily: one row per fraud_type, var_value and payment day).
-- Assigns each BIN to one of $n_folds folds, stratified by fraud rate and number of payments.
-- Parameters: $n_folds (int)
-- Fixed here: 4 volume bands, 4 fraud-rate bands, seed '0' (change the seed for a different random split).

with agg_df as (

    select  *
        ,   case when payment_date >= max(payment_date) over (partition by fraud_type) - 30 then 'Out-of-Time'
                else 'Train'
                end                as pre_dimension
    from df
    where var_value is not null

) , train as (

    select * from agg_df
    where pre_dimension = 'Train'

) , bin_fraud_rate as (

    select  var_value
        ,   fraud_type
        ,   sum(num_payments) as num_payments
        ,   sum(num_fraud) / sum(num_payments) as fraud_rate
    from train
    group by 1, 2

) , strata as (

    select  *
        ,   ntile(4) over (partition by fraud_type order by num_payments, var_value) as volume_band
        -- BINs with no fraud get their own band, so zero-rate ties don't spill into the rate bands
        ,   case when fraud_rate = 0 then 0
                 else ntile(4) over (partition by fraud_type, fraud_rate > 0 order by fraud_rate, var_value)
            end                                   as fraud_band
    from bin_fraud_rate

) , bin_blocks as (

    -- within each stratum, consecutive groups of $n_folds BINs of similar volume
    select  *
        ,   floor((row_number() over (
                partition by fraud_type, fraud_band, volume_band
                order by num_payments desc, var_value
            ) - 1) / $n_folds)::int as block
    from strata

) , bin_sample as (

    -- each block puts one BIN in each fold, in a random (seeded) order:
    -- folds stay balanced on volume and fraud rate, but which BIN goes where is random
    select  var_value
        ,   fraud_band
        ,   volume_band
        ,   fraud_type
        ,   row_number() over (
                partition by fraud_type, fraud_band, volume_band, block
                order by hash(var_value::varchar || '0')
            ) - 1 as fold
    from bin_blocks

)

-- distinct: df has a row per fraud_type, but a BIN-day gets one label whatever the fraud_type
select  bse.var_value
    ,   bse.fraud_type
    ,   bse.payment_date
    ,   bse.num_payments
    ,   bse.num_fraud
    ,   case when pre_dimension = 'Out-of-Time' then 'Out-of-Time'
            when fold = 1 then 'Validation'
            else 'Train'
        end as dimension

from agg_df as bse
left join bin_sample as dim
    on bse.var_value = dim.var_value
    and bse.fraud_type = dim.fraud_type

order by bse.payment_date, bse.var_value, bse.fraud_type

;
