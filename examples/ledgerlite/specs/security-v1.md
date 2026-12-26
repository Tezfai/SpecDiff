# LedgerLite Security Requirements

Version 1

## 1 Access control

### SEC-009

LedgerLite shall require authentication for every page that shows ledger data.

### SEC-012

Users shall change their password every 90 days.

### SEC-017

Authenticated web sessions should expire after
60 minutes of inactivity.

### SEC-018

Authenticated web sessions shall end 12 hours after sign-in, regardless of activity.

### SEC-021

The system shall lock an account after 5 consecutive failed sign-in attempts.

### SEC-024

Sessions on shared devices should end within a reasonable time.

## 2 Data protection

### SEC-030

LedgerLite shall encrypt customer records at rest and in transit.

## 3 Audit

### SEC-022

Audit exports shall finish within 1 hour.

### SEC-025

Failed sign-in attempts shall be logged.

### SEC-026

Password changes shall be logged.
