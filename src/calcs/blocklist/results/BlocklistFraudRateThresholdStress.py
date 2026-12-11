import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from calcs.blocklist.results.target_columns import labels_for


class BlocklistFraudRateThresholdStress(pd.DataFrame):
    """
    A subclass of pandas DataFrame that represents a time series of blocklist data.
    """

    @property
    def _constructor(self):
        return BlocklistFraudRateThresholdStress

    def plot(self) -> go.Figure:
        c = labels_for(self)    # counts or EUR, by the model's target

        # one chart: rates on the left axis, counts on a second y-axis on the right
        fig = make_subplots(specs=[[{"secondary_y": True}]])

        fig.add_trace(go.Bar(
            x=self["fraud_rate_threshold"],
            y=self["fraud_prevented"],
            name=f'{c["unit"]} Fraud Prevented',
            marker=dict(color='green'),
            opacity=0.5,
        ), secondary_y=True)
        fig.add_trace(go.Bar(
            x=self["fraud_rate_threshold"],
            y=self["approved_payments_prevented"],
            name=f'{c["unit"]} Approved Payments Prevented',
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
        fig.update_yaxes(title_text=c["axis"], showgrid=False, secondary_y=True)
        fig.update_layout(barmode="group", hovermode="x unified")
        fig.update_xaxes(title_text="Fraud Rate Threshold", tickformat=".2%")

        return fig
