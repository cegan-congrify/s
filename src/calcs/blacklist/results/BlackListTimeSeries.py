import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from calcs.blacklist.results.target_columns import labels_for


class BlackListTimeSeries(pd.DataFrame):
    """
    A subclass of pandas DataFrame that represents a time series of blacklist data.
    """

    @property
    def _constructor(self):
        return BlackListTimeSeries

    def plot(self) -> go.Figure:
        c = labels_for(self)    # counts or EUR, by the model's target

        # one subplot with a second y-axis on the right for the counts
        fig = make_subplots(specs=[[{"secondary_y": True}]])

        fig.add_trace(go.Scatter(
            x=self["payment_date"],
            y=self["fraud_rate"],
            mode='lines+markers',
            name='Fraud Rate',
            line=dict(color='blue', width=2),
            marker=dict(size=6)
        ))
        fig.add_trace(go.Scatter(
            x=self["payment_date"],
            y=self["fraud_rate_post_block"],
            mode='lines+markers',
            name='Hard Fraud Rate Post Block',
            line=dict(color='red', width=2),
            marker=dict(size=6)
        ))
        fig.add_trace(go.Bar(
            x=self["payment_date"],
            y=self["fraud_prevented"],
            name=f'{c["unit"]} Fraud Prevented',
            marker=dict(color='green'),
            opacity=0.5,
        ), secondary_y=True)
        fig.add_trace(go.Bar(
            x=self["payment_date"],
            y=self["approved_payments_prevented"],
            name=f'{c["unit"]} Approved Payments Prevented',
            marker=dict(color='orange'),
            opacity=0.5,
        ), secondary_y=True)

        fig.update_yaxes(title_text="Hard fraud rate", tickformat=".2%", secondary_y=False)
        fig.update_yaxes(title_text=c["axis"], showgrid=False, secondary_y=True)
        fig.update_layout(barmode="group", hovermode="x unified")

        return fig
