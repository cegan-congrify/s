with fwd as (

    select  *
        ,   sum(num_fraud)                over w as fwd_fraud
        ,   sum(num_payments - num_fraud) over w as fwd_good
    from table_df
    window w as (
        partition by fraud_type, var_value, trailing_days
        order by processed_on_date
        range between current row and unbounded following
    )

) , snaps as (

    select *
    from fwd
    -- where has_full_window

) , preamble as (

    select  *
        ,   sum(fwd_fraud) over r / sum(fwd_fraud) over p as fraud_prevention_rate
        ,   sum(fwd_good)  over r / sum(fwd_good)  over p as approval_loss_rate
        ,   sum(fwd_fraud) over p as tot_fraud
        ,   sum(fwd_good)  over p as tot_good
    from snaps
    window
        p as (partition by fraud_type, trailing_days, processed_on_date),
        r as (partition by fraud_type, trailing_days, processed_on_date
            order by var_trailing_fraud_rate desc range unbounded preceding)

) 
select * from preamble 
where tot_fraud > 0 and tot_good > 0
