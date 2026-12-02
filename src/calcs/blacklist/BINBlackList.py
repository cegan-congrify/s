from pyarrow.lib import Table

from calcs.blacklist.base import BlackListBase


class BINBlackList(BlackListBase):

    def __init__(self, merchant_id: str):
        super().__init__(merchant_id)

    @property
    def var_name(self) -> str:
         return "bin"

    def ext_df(self) -> Table:
        query = f"""
        with tef as (

            select *
            from harmonized_data.TRANSACTION_EVENTS_FINAL
            where event_type in ('Authorization','Purchase')
                and congrify_merchant_id in (
                    '{self.merchant_id}'
                )
                and date(ingested_on_utc) < today()

        ) , max_date as (

            select  original_payment_id
                ,   max(processed_on_utc) as max_processed_on_utc
            from tef
            group by 1

        )

        select  bse.original_payment_id
            ,   bse.congrify_merchant_id
            ,   {self.var_name} as var_value
            ,   processed_on_utc
            ,   case when reason_code in (
                        '04 : Pick-up', '41 : Lost card', '43 : Stolen card, pick-up'
                    ) then 1 else 0 
                end as hard_fraud
            ,   get_psp_value_v2(psp) as psp

        from tef as bse
        inner join max_date as dim
            on bse.original_payment_id = dim.original_payment_id
            and bse.processed_on_utc = dim.max_processed_on_utc

        settings join_use_nulls = 1
        """

        return self.ch_client.query_arrow(query)

    