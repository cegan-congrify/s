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

        # one chart: rates on the left axis, counts on a second y-axis on the right
        fig = make_subplots(specs=[[{"secondary_y": True}]])

        fig.add_trace(go.Bar(
            x=self["fraud_rate_threshold"],
            y=self["num_fraud_prevented"],
            name='Num Fraud Prevented',
            marker=dict(color='green'),
            opacity=0.5,
        ), secondary_y=True)
        fig.add_trace(go.Bar(
            x=self["fraud_rate_threshold"],
            y=self["num_approved_payments_prevented"],
            name='Num Approved Payments Prevented',
            marker=dict(color='orange'),
            opacity=0.5,
        ), secondary_y=True)
        fig.add_trace(go.Scatter(
            x=self["fraud_rate_threshold"],
            y=self["fraud_rate_post_block"],
            mode='lines+markers',
            name='Fraud Rate Post Block',
            line=dict(color='red', width=2),
            marker=dict(size=6)
        ), secondary_y=False)

        fig.add_trace(go.Scatter(
            x=self["fraud_rate_threshold"],
            y=self["fraud_prevention_rate"],
            mode='lines+markers',
            name='Fraud Prevention Rate',
            line=dict(color='green', width=2, dash='dash'),
            marker=dict(size=6)
        ), secondary_y=False)
        fig.add_trace(go.Scatter(
            x=self["fraud_rate_threshold"],
            y=self["approval_loss_rate"],
            mode='lines+markers',
            name='Approval Loss Rate',
            line=dict(color='orange', width=2, dash='dash'),
            marker=dict(size=6)
        ), secondary_y=False)

        fig.update_yaxes(title_text="Rate", tickformat=".1%", secondary_y=False)
        fig.update_yaxes(title_text="Count prevented", showgrid=False, secondary_y=True)
        fig.update_layout(barmode="group", hovermode="x unified")
        fig.update_xaxes(title_text="Fraud Rate Threshold", tickformat=".2%")

        return fig
