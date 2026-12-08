with pts as (

    select  fraud_type
        ,   trailing_days
        ,   processed_on_date
        ,   approval_loss_rate                          as x
        ,   fraud_prevention_rate                       as y
        ,   lag(approval_loss_rate, 1, 0)    over w     as prev_x
        ,   lag(fraud_prevention_rate, 1, 0) over w     as prev_y
        ,   fwd_fraud
    from train
    window w as (
        partition by fraud_type, trailing_days, processed_on_date
        order by approval_loss_rate, fraud_prevention_rate
    )

) , auc as (

    select  fraud_type
        ,   trailing_days
        ,   processed_on_date
        ,   sum((x - prev_x) * (y + prev_y) / 2) as area
        ,   sum(fwd_fraud) as fwd_fraud
    from pts
    group by all

) 
select  fraud_type
    ,   trailing_days
    ,   sum(area * fwd_fraud) / sum(fwd_fraud) as auc
from auc
group by 1, 2
order by 1, 2
