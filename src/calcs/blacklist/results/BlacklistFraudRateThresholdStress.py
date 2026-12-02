import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


class BlacklistFraudRateThresholdStress(pd.DataFrame):
    """
    A subclass of pandas DataFrame that represents a time series of blacklist data.
    """

    @property
    def _constructor(self):
        return BlacklistFraudRateThresholdStress

    def plot(self) -> go.Figure:

        # one subplot with a second y-axis on the right for the counts
        fig = make_subplots(specs=[[{"secondary_y": True}]])

        fig.add_trace(go.Scatter(
            x=self["fraud_rate_threshold"],
            y=self["hard_fraud_rate"],
            mode='lines+markers',
            name='Hard Fraud Rate',
            line=dict(color='blue', width=2),
            marker=dict(size=6)
        ))
        fig.add_trace(go.Scatter(
            x=self["fraud_rate_threshold"],
            y=self["hard_fraud_rate_post_block"],
            mode='lines+markers',
            name='Hard Fraud Rate Post Block',
            line=dict(color='red', width=2),
            marker=dict(size=6)
        ))
        fig.add_trace(go.Bar(
            x=self["fraud_rate_threshold"],
            y=self["num_hard_fraud_prevented"],
            name='Num Hard Fraud Prevented',
            marker=dict(color='green'),
            opacity=0.5,
        ), secondary_y=True)
        fig.add_trace(go.Bar(
            x=self["fraud_rate_threshold"],
            y=self["num_payments_prevented"],
            name='Num Payments Prevented',
            marker=dict(color='orange'),
            opacity=0.5,
        ), secondary_y=True)

        fig.update_yaxes(title_text="Hard fraud rate", tickformat=".1%", secondary_y=False)
        fig.update_yaxes(title_text="Count prevented", showgrid=False, secondary_y=True)
        fig.update_layout(barmode="group", hovermode="x unified")
        fig.update_xaxes(title_text="Fraud Rate Threshold", tickformat=".1%")

        return fig
