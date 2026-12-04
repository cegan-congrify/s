import duckdb

from duckdb import DuckDBPyRelation

from calcs.blacklist.base import BlackListBase


class BINBlackList(BlackListBase):

    def __init__(self, merchant_id: str):
        super().__init__(merchant_id)

    @property
    def var_name(self) -> str:
         return "bin"

    def ext_df(self) -> DuckDBPyRelation:
        query = f"""-- sql
        with latest as (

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

        )

        -- Two regimes, fraud and approved; payments that are neither are dropped
        select  var_value
            ,   toDate32(latest_processed_on_utc)       as processed_on_date
            ,   countIf(is_fraud or is_approved)        as num_payments
            ,   countIf(is_fraud)                       as num_fraud
        from latest
        where var_value is not null
            and (is_fraud or is_approved)
        group by 1, 2
        """

        tbl = self.ch_client.query_arrow(query)

        rel = duckdb.from_arrow(tbl)         # or make a relation explicitly
        return rel
