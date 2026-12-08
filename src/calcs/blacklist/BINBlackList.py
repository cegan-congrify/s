import duckdb

from duckdb import DuckDBPyRelation

from calcs.blacklist.base import BlackListBase, BlackListDataExtractionBase


class BINBlackListDataExtraction(BlackListDataExtractionBase):

    def __init__(self, merchant_id: str):
        super().__init__(merchant_id)

    @property
    def var_name(self) -> str:
         return "bin"

    def ext_df(self) -> DuckDBPyRelation:
        query = f"""-- sql
        with fraud_chargebacks as (
            
            select  payment_reference
                ,   max(payment_date_utc) as payment_date_utc
                ,   min(dispute_date_utc) as dispute_date_utc
            from harmonized_data.CHARGEBACKS_FINAL
            where congrify_merchant_id = '{self.merchant_id}'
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

        ) , median_days as (
        
            select toInt32(round(median(dateDiff('day', payment_date_utc, dispute_date_utc)))) as median_days_to_fraud
            from fraud_chargebacks
        
        ) , latest as (

            -- one row per payment, taken from its latest event.
            -- The flags are computed per event first, so a NULL reason_code / status on the
            -- latest event isn't skipped by argMax in favour of an earlier event's value.
            select  original_payment_id
                ,   argMax(tuple({self.var_name}), processed_on_utc).1     as var_value
                ,   max(processed_on_utc)                                  as latest_processed_on_utc
                ,   argMax(
                        ifNull(reason_code, '') in (
                            '04 : Pick-up', '41 : Lost card', '43 : Stolen card, pick-up'
                        )
                    ,   processed_on_utc)                                  as is_fraud
                ,   argMax(ifNull(status, '') = 'Approved', processed_on_utc) as is_approved
            from harmonized_data.TRANSACTION_EVENTS_FINAL
            where event_type in ('Authorization','Purchase')
                and congrify_merchant_id = '{self.merchant_id}'
                and date(ingested_on_utc) < today()
            group by 1

        ) , cb_fraud as (
        
            select  bse.original_payment_id
                ,   bse.var_value
                ,   coalesce(cb.dispute_date_utc, addDays(bse.latest_processed_on_utc, dy.median_days_to_fraud)) as latest_processed_on_utc
                ,   cb.payment_reference is not null as is_fraud
                ,   bse.is_approved
            from latest as bse
            left join fraud_chargebacks as cb
                on bse.original_payment_id = cb.payment_reference
            cross join median_days as dy

        )

        -- Two regimes, fraud and approved; payments that are neither are dropped
        select  'Hard Fraud' as fraud_type
            ,   var_value
            ,   toDate32(latest_processed_on_utc)       as processed_on_date
            ,   countIf(is_fraud or is_approved)        as num_payments
            ,   countIf(is_fraud)                       as num_fraud
        from latest
        where var_value is not null
            and (is_fraud or is_approved)
        group by 1, 2, 3

            union all

        select  'Chargeback Fraud' as fraud_type
            ,   var_value
            ,   toDate32(latest_processed_on_utc)       as processed_on_date
            ,   countIf(is_fraud or is_approved)        as num_payments
            ,   countIf(is_fraud)                       as num_fraud
        from cb_fraud
        where var_value is not null
            and (is_fraud or is_approved)
            and processed_on_date < today()
        group by 1, 2, 3
        
        settings join_use_nulls = 1        
        """

        tbl = self.ch_client.query_arrow(query)

        rel = duckdb.from_arrow(tbl)         # or make a relation explicitly
        return rel


class BINBlackList(BlackListBase):

    def __init__(self, merchant_id: str):
        data = BINBlackListDataExtraction(merchant_id)
        super().__init__(data)
