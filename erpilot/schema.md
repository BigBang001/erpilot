# ERPilot dataset — multi-country real-estate ERP (synthetic)

SQL dialect: DuckDB. Today's date is 2026-12-01; use DATE '2026-12-01' for "today", never CURRENT_DATE.

## Tables

currency_rate(currency PK, rate_to_usd)
  - Multiply a local amount by rate_to_usd to get US dollars.

branch(name PK, country, currency)
  - Sales branches in the United Kingdom, United States, Germany, India and United Arab Emirates.
  - Every amount recorded at a branch is in that branch's currency.

project(name PK, project_name, branch (FK to branch.name), launch_date)

unit(name PK, project (FK to project.name), unit_type, area_sqm, price_per_sqm, availability)
  - unit_type: 'Studio' | '1 Bedroom' | '2 Bedroom' | '3 Bedroom' | 'Villa'
  - availability: 'Available' | 'Sold'

employee(name PK, employee_name, branch (FK to branch.name), designation, status, date_of_joining, relieving_date)
  - status: 'Active' | 'Left'

customer(name PK, customer_name, phone, email, country, created_on)
  - email may be NULL. country is where the customer lives, not where they bought.

booking(name PK, customer (FK to customer.name), unit (FK to unit.name), project (FK to project.name),
        branch (FK to branch.name), sales_person (FK to employee.name), booking_date, currency,
        grand_total, advance_paid, status, docstatus)
  - One booking = one unit sold to one customer.
  - grand_total: full price; advance_paid: total received so far. Both in the booking's currency.
  - status: 'Open' | 'Completed' | 'Closed' | 'Cancelled'. Only 'Open' bookings are live.
  - docstatus: 1 = submitted, 2 = cancelled.

payment_schedule(booking (FK to booking.name), idx, instalment, payment_amount, paid_amount,
                 outstanding, status, due_date)
  - Instalments of a booking, in order of idx, in the booking's currency.
  - instalment: 'Reservation Deposit', 'Contract Signing', 'Foundation', 'Structure', 'Roof',
    'Interior', 'Handover'.
  - status 'Due' = the instalment can be billed (its milestone is reached); 'Not Due' = not yet.
  - due_date: when it became due. Can be NULL even when status = 'Due' (data gap).
  - outstanding = payment_amount - paid_amount.

construction_stage(booking (FK to booking.name), stage, target_date, completed_on, status)
  - stage: 'Foundation', 'Structure', 'Roof', 'Interior', 'Handover'.
  - status: 'Completed' | 'In Progress' | 'Planned'.

receipt(name PK, booking (FK to booking.name), customer (FK to customer.name), branch (FK to branch.name),
        posting_date, currency, amount, mode, docstatus)
  - Money received from customers. branch is where it was received; it can differ from the
    booking's branch (always the same country).
  - mode: 'Card' | 'Cheque' | 'Bank Transfer' | 'Cash'.
  - docstatus: 0 = draft, 1 = submitted, 2 = cancelled. Only docstatus = 1 is real money.

fund_transfer(name PK, from_branch (FK to branch.name), to_branch (FK to branch.name), currency, amount,
              posting_date, received_on, status)
  - Money moved between two branches of the same country.
  - status: 'In Transit' | 'Received'. received_on is NULL while in transit.

## Business rules
- Amounts in different currencies must never be added directly. For totals across
  currencies, convert to USD with currency_rate.
- "Overdue" = payment_schedule row with status = 'Due' and outstanding > 0, on an 'Open'
  booking. Days overdue = DATE '2026-12-01' - due_date.
- Money received / collections = SUM(receipt.amount) WHERE docstatus = 1.
- Sales / bookings exclude status = 'Cancelled' unless the question says otherwise.
