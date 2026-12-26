# LedgerLite Security Requirements

Version 2

## 1 Access control

### SEC-009

LedgerLite shall require authentication for every page that shows ledger data.

### SEC-012

Administrators shall use multi-factor authentication to sign in.

### SEC-021

After 5 consecutive failed sign-in attempts, the system shall lock the account.

## 2 Data protection

### SEC-040

LedgerLite shall encrypt customer records at rest.

### SEC-041

LedgerLite shall encrypt customer records in transit.

## 3 Audit

### SEC-022

Audit exports shall finish within 60 minutes.

### SEC-045

Failed sign-in attempts and password changes shall be logged.

## 4 Session management

### SEC-018

Authenticated web sessions shall end 12 hours after sign-in, regardless of activity.

### SEC-024

Sessions on shared devices should end promptly.

### SEC-031

Authenticated web sessions shall expire after
15 minutes of inactivity. Refresh tokens shall
not extend the inactivity window.
