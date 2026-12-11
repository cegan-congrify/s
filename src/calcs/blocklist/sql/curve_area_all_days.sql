-- DuckDB query, run against `train` (the output of train.sql).
-- Area under the fraud_prevention_rate (y) vs approval_loss_rate (x) curve per fraud_type and
-- trailing_days, by the trapezoid rule from (0, 0). Ties in block_score are one point, so a tied
-- group gets half credit, as in the Mann-Whitney AUC.

with pts as (

    select  fraud_type
        ,   trailing_days
        ,   approval_loss_rate                          as x
        ,   fraud_prevention_rate                       as y
        ,   lag(approval_loss_rate, 1, 0)    over w     as prev_x
        ,   lag(fraud_prevention_rate, 1, 0) over w     as prev_y
    from train
    window w as (partition by fraud_type, trailing_days order by point)

)

select  fraud_type
    ,   trailing_days
    ,   sum((x - prev_x) * (y + prev_y) / 2) as auc
from pts
group by 1, 2
order by 1, 2
