# Blocklist Model Methology

## Intorduction
IxoPay Payments Intelligence (PI) has set out an approach for merchants to identify risky events with respect to but not limited to fraudulent behaviour. The goal of this model is to identify clusters of transactions that have historically high levels of risky behaviours. The merchant can take action on these via a block (or otherwise) and reduce such risky behaviours going forward.

IxoPay PI has access to historical transaction-level data (BIN, Issuer Country, etc) and customer-level data (email, IP-address). This means that the risky behaviours can be identified. This document sets out IxoPay PI's approach to doing this.

## Scope
At the time of writing, the model was trained to identify three types of fruad:

 - Chargeback Fraud - The consumer raises a chargeback 
 - Lost 

These definitions are not set in stone and can change with updates to underlying data.

## Methodology

## Design

