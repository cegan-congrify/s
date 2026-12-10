-- ClickHouse query: the extract for var_name "bin" (see EXTRACTORS in extract.py).
-- Parameters (bound by ClickHouse):
--   {merchant_id:String}   the merchant
--   {since:Date32}         only payments made on or after this date
--
-- Output, as every extract script must return (see REQUIRED_COLUMNS in extract.py):
-- one row per fraud_type, var_value, payment_date and dispute_date (the day the fraud became
-- known; NULL for payments that aren't fraud), with num_payments and num_fraud.
-- Two regimes per fraud_type, fraud and approved; payments that are neither are dropped.
-- TRANSACTION_EVENTS_FINAL is scanned once: the fraud types come from an array join over the
-- flags, rather than one union branch (and one scan) each.

with fraud_chargebacks as (

    select  payment_reference
        ,   max(payment_date_utc) as payment_date_utc
        ,   min(dispute_date_utc) as dispute_date_utc
    from harmonized_data.CHARGEBACKS_FINAL as bse
    where congrify_merchant_id = {merchant_id:String}
        and bse.payment_date_utc >= {since:Date32}
        and dispute_reason in (
            'Fraud (Card Not Present)',
            'Fraud (Card Present/Stolen/Lost)',
            'Counterfeit Card Fraud',
            'Account Takeover Fraud',
            'Fraudulent Application',
            'Fraud (Social Engineering)',
            'Unauthorized Fraud',
            'Unknown Fraud Reason',
            'Altered Amount'
        )
    group by 1
    -- Only including valid records
    having dispute_date_utc >= payment_date_utc

) , latest as (

    -- one row per payment, taken from its latest event.
    -- The flags are computed per event first, so a NULL reason_code / status on the
    -- latest event isn't skipped by argMax in favour of an earlier event's value.
    -- Every column is taken at the latest event, so dropping events before {since} keeps
    -- exactly the payments whose latest event is on or after it, unchanged.
    select  original_payment_id
        ,   argMax(tuple(bin), processed_on_utc).1                        as var_value
        ,   max(processed_on_utc)                                        as latest_processed_on_utc
        ,   argMax(
                ifNull(reason_code, '') in (
                    '04 : Pick-up', '41 : Lost card', '43 : Stolen card, pick-up'
                )
            ,   processed_on_utc)                                        as is_lost_stolen_fraud
        ,   argMax(
                ifNull(reason_code, '') in (
                    '34 : Suspected fraud, capture', '59 : Suspected Fraud'
                )
            ,   processed_on_utc)                                        as is_suspected_fraud
        ,   argMax(ifNull(status, '') = 'Approved', processed_on_utc)    as is_approved
    from harmonized_data.TRANSACTION_EVENTS_FINAL
    where event_type in ('Authorization','Purchase')
        and congrify_merchant_id = {merchant_id:String}
        and processed_on_utc >= {since:Date32}
        and date(ingested_on_utc) < today()
    group by 1

) , flags as (

    select  bse.var_value
        ,   toDate32(bse.latest_processed_on_utc)       as payment_date
        ,   bse.is_approved
        ,   bse.is_lost_stolen_fraud
        ,   bse.is_suspected_fraud
        ,   cb.payment_reference is not null            as is_chargeback_fraud
        ,   toDate32(cb.dispute_date_utc)               as chargeback_date      -- NULL if none so far
    from latest as bse
    left join fraud_chargebacks as cb
        on bse.original_payment_id = cb.payment_reference
    where bse.var_value is not null

) , typed as (

    -- one copy of every payment per fraud_type
    select  fraud_type
        ,   var_value
        ,   payment_date
        ,   is_approved
        ,   multiIf(
                fraud_type = 'Chargeback Fraud',  is_chargeback_fraud,
                fraud_type = 'Lost-Stolen Fraud', is_lost_stolen_fraud,
                                                  is_suspected_fraud
            )                                           as is_fraud
        -- a chargeback is known when it's disputed; a decline is known the day of the payment
        ,   if(fraud_type = 'Chargeback Fraud', chargeback_date,
               if(is_fraud, payment_date, NULL))        as dispute_date
    from flags
    array join ['Lost-Stolen Fraud', 'Suspected Fraud', 'Chargeback Fraud'] as fraud_type

)

select  fraud_type
    ,   var_value
    ,   payment_date
    ,   dispute_date
    ,   countIf(is_fraud or is_approved)    as num_payments
    ,   countIf(is_fraud)                   as num_fraud
from typed
where (is_fraud or is_approved)
    and payment_date < today()
group by fraud_type, var_value, payment_date, dispute_date

settings join_use_nulls = 1
