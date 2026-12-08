-- DuckDB query, run against `df` (the ext_df extract: one row per fraud_type, var_value and day)
-- and `sample_dim` (the output of sample_df.sql). Uses Train rows only, so the Validation and
-- Out-of-Time scores stay honest.
--
-- Empirical Bayes (method of moments) estimate of the beta-binomial prior strength alpha, per
-- fraud_type, for the shrunk rate:
--     shrunk_rate = (var_fraud + alpha * p) / (var_payments + alpha)
--
-- With n_i payments and rate r_i per var_value, merchant rate p, k var_values and N payments:
--     rho   = (sum n_i (r_i - p)^2 / (p (1 - p)) - (k - 1)) / (N - k)
--     alpha = 1 / rho - 1
-- rho is the share of the variance due to real differences between var_values rather than
-- sampling noise. rho <= 0 means no real differences: rho is floored, so alpha hits the cap
-- and every var_value is pulled almost fully to p.
-- Parameters: $max_prior_strength (double)

with train_days as (

    select  d.fraud_type
        ,   d.var_value
        ,   d.num_payments
        ,   d.num_fraud
    from df as d

) , bins as (

    select  fraud_type
        ,   var_value
        ,   sum(num_payments)   as n
        ,   sum(num_fraud)      as x
    from train_days
    group by 1, 2
    having sum(num_payments) > 0

) , merchant as (

    select  fraud_type
        ,   sum(x) / sum(n)     as p
        ,   count(*)            as k
        ,   sum(n)              as big_n
    from bins
    group by 1

) , stats as (

    select  m.fraud_type
        ,   m.p
        ,   m.k
        ,   m.big_n
        ,   sum(b.n * power(b.x / b.n - m.p, 2)) as weighted_ss
    from bins as b
    inner join merchant as m using (fraud_type)
    group by all

)

select  fraud_type
    ,   p                                                   as merchant_fraud_rate
    ,   k                                                   as num_var_values
    ,   big_n                                               as num_payments
    -- undefined when there's no fraud (p = 0), every payment is fraud (p = 1), or one var_value
    ,   case when p > 0 and p < 1 and big_n > k
            then greatest((weighted_ss / (p * (1 - p)) - (k - 1)) / (big_n - k), 1e-9)
        end                                                 as rho
    ,   1 / rho - 1                                         as prior_strength
from stats
order by 1
