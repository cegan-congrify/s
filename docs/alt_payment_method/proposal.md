# Alternative Payment Method Approach

## Introduction
This document sets out an approach for merchants to increase their overall approval rate via payment method switching. IxoPay Payments Intelligence (PI) wants to provide the merchant with accurate and precise analytics so the merchant can suggest to their consumer to improve approval rate.

## Methodology
This section sets out rationale behind the insights that IxoPay (PI) will show the merchant.

### Key Performance Indicator
The Key Performance Indicator is the *Retry Approval Rate*: of all payment attempts that were declined, the share whose **next** attempt was approved, broken down by the payment method of the declined attempt and the payment method of the next attempt.

In other words, if a consumer's payment is declined using payment method A and they try again using payment method B, how often does that second attempt succeed?

The KPI is calculated as follows:

1. **Attempts in scope.** Only `Authorization` and `Purchase` events with a final status of `Approved`, `Gateway Declined` or `Issuer Declined` are included. Attempts with an `Empty` payment method are excluded, because these come from PSPs sending incomplete data.
2. **Next attempt.** Attempts are grouped by consumer (see [Linking Payment Attempts](#linking-payment-attempts)) and by transaction amount, then ordered by processing time. The next attempt is the one immediately after the declined attempt in that group.
3. **Starting point.** Every declined attempt (`Gateway Declined` or `Issuer Declined`) is a starting point. Approved attempts are only counted as possible next attempts.
4. **Outcome.** A starting point counts as a success if its next attempt is `Approved`, and as a failure otherwise. This includes the case where the next attempt was also declined.
5. **Aggregation.** The approval rate for each pair *(first payment method → next payment method)* is the number of successes divided by the number of declined attempts for that pair.

Declined attempts with no next attempt are reported on their own as *(no retry)*. They show how often consumers give up after a decline, and they are left out of the approval rate for each pair.

### Linking Payment Attempts
Currently IxoPay does not have a unique ID to identify payment intent events. IxoPay PI are dependent on assumptions to derive this. In the development phase of this analysis the transactions chains were linked via common values of `congrify_payer_id` and `event_amount`. This has the following assumptions:

 - `congrify_payer_id` does not vary by payment method
 - `event_amount` does not vary per payment intent

IN the analysis, no timeouts are used. This may be introduced in later iterations.

The linkage approach is only as good as the validity of the `congrify_payer_id`. This is discussed further in (see [Customer ID](#customer-id)).

IxoPay PI is aware of the selection bias implied by this approach. Because of this it is assumed that the customers who try with different payment methods do not differ than those who re-attempt with the same method.

## Significance and Sample Size
According to analysis done, re-attempts with different payment methods occur much less often than those with the same payment method. This sample-size imbalance must be accounted for. 

For example, a `Card Payment` decline was followed by another `Card Payment` attempt 5,003,694 times, with an approval rate of 33.3%. It was followed by a `PayPal` attempt only 4 times, and all 4 were approved. A raw approval rate of 100% from 4 attempts is not enough evidence to recommend PayPal to a consumer.

### Confidence Intervals
For every pair *(first payment method → next payment method)*, a 95% confidence interval is calculated around the Retry Approval Rate using the Wilson score interval:

$$
\frac{\hat{p} + \frac{z^2}{2n} \pm z\sqrt{\frac{\hat{p}(1-\hat{p})}{n} + \frac{z^2}{4n^2}}}{1 + \frac{z^2}{n}}
$$

where $\hat{p}$ is the observed Retry Approval Rate, $n$ is the number of declined attempts for the pair, and $z = 1.96$ for a 95% confidence level.

For the `Card Payment → PayPal` example above, the interval is 51.0% to 100%.

### Recommendation Rule
The baseline for each first payment method is retrying with the **same** payment method, because that is what the consumer would otherwise do. An alternative payment method B is recommended after a decline with payment method A only when both of these hold:

1. **It is significantly better than the baseline.** The lower bound of the interval for *A → B* is above the upper bound of the interval for *A → A*. This means the two intervals do not overlap. This is a conservative test, but it is easy to explain to merchants, and it also protects against a baseline that is itself based on few attempts.
2. **It has enough data.** The pair has at least 30 declined attempts. This is a business threshold so that no recommendation rests on a handful of transactions.

Where more than one payment method qualifies, they are ranked by the lower bound of their interval. The top suggestion is therefore the method we are most confident in, not the one with the highest raw rate.

## Considerations
These are issues that must be considered before the deployment of the Alternative Payment Method Analytics.

### Customer ID
At the time of writing the `congrify_payer_id` is not a confirmed single view of the customer. IxoPay PI will have to consider the following:

#### Customer Single View
This involes creating data source that captures the unique profile of the customer along with some customer-specific information (address, phone number, device ID etc). 

| Pros | Cons |
|------|------|
| Will create an ultimate source of truth for customer-specific data | Can be time consuming to build |
| Can be used widely for other tasks | |

This is the ideal approach.

#### Use email
This involves using the consumer email address to link customers. The `payer_email` field is not populated and must be propagated better but it is possible to propagate this relatively straightforwardly.

| Pros | Cons |
|------|------|
| Merchants typically use email to distinguish between customers | Can break payment chains if customers use different emails |
| Is easy to implement | Availability of email data may vary by PSP |

This is the proposed approach.

The decision for this is to use the payer email in the short-term until a more integral customer-specific data structure is built

### Deployment Drift
At the time of writing, IxoPay PI does not provide recomendations about payment method switching. Deploying these recomendations to merchants will likely encourage more customers to pay using alternative methods. This will naturally cause data drift in the analysis and the hypotheses derived in the development phase may change.