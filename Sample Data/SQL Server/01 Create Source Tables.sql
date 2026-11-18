IF DB_NAME() <> N'CedarlineTempSample'
    THROW 50000, N'Select the dedicated CedarlineTempSample database first.', 1;

SET XACT_ABORT ON;

BEGIN TRANSACTION;

EXEC sys.sp_executesql N'CREATE SCHEMA src;';

EXEC sys.sp_executesql N'CREATE SCHEMA dw;';

EXEC sys.sp_executesql N'CREATE SCHEMA bi;';

CREATE TABLE [src].[country] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[region] (
    id BIGINT NOT NULL PRIMARY KEY,
    country_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (country_id) REFERENCES [src].[country] (id)
);

CREATE TABLE [src].[market] (
    id BIGINT NOT NULL PRIMARY KEY,
    region_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (region_id) REFERENCES [src].[region] (id)
);

CREATE TABLE [src].[postal_zone] (
    id BIGINT NOT NULL PRIMARY KEY,
    market_id BIGINT NOT NULL,
    label NVARCHAR(250) NOT NULL,
    FOREIGN KEY (market_id) REFERENCES [src].[market] (id)
);

CREATE TABLE [src].[site] (
    id BIGINT NOT NULL PRIMARY KEY,
    market_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    commissioned_date DATE NOT NULL,
    FOREIGN KEY (market_id) REFERENCES [src].[market] (id)
);

CREATE TABLE [src].[department] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[team] (
    id BIGINT NOT NULL PRIMARY KEY,
    department_id BIGINT NOT NULL,
    region_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (department_id) REFERENCES [src].[department] (id),
    FOREIGN KEY (region_id) REFERENCES [src].[region] (id)
);

CREATE TABLE [src].[employee] (
    id BIGINT NOT NULL PRIMARY KEY,
    department_id BIGINT NOT NULL,
    region_id BIGINT NOT NULL,
    display_name NVARCHAR(250) NOT NULL,
    start_date DATE NOT NULL,
    FOREIGN KEY (department_id) REFERENCES [src].[department] (id),
    FOREIGN KEY (region_id) REFERENCES [src].[region] (id)
);

CREATE TABLE [src].[employee_team] (
    id BIGINT NOT NULL PRIMARY KEY,
    employee_id BIGINT NOT NULL,
    team_id BIGINT NOT NULL,
    assigned_date DATE NOT NULL,
    FOREIGN KEY (employee_id) REFERENCES [src].[employee] (id),
    FOREIGN KEY (team_id) REFERENCES [src].[team] (id)
);

CREATE TABLE [src].[team_schedule] (
    id BIGINT NOT NULL PRIMARY KEY,
    team_id BIGINT NOT NULL,
    weekday BIGINT NOT NULL,
    shift_start NVARCHAR(250) NOT NULL,
    shift_end NVARCHAR(250) NOT NULL,
    FOREIGN KEY (team_id) REFERENCES [src].[team] (id)
);

CREATE TABLE [src].[customer_type] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[customer] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_type_id BIGINT NOT NULL,
    market_id BIGINT NOT NULL,
    display_name NVARCHAR(250) NOT NULL,
    joined_date DATE NOT NULL,
    FOREIGN KEY (customer_type_id) REFERENCES [src].[customer_type] (id),
    FOREIGN KEY (market_id) REFERENCES [src].[market] (id)
);

CREATE TABLE [src].[contact_method] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[customer_contact] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    contact_method_id BIGINT NOT NULL,
    contact_value NVARCHAR(250) NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (contact_method_id) REFERENCES [src].[contact_method] (id)
);

CREATE TABLE [src].[customer_address] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    postal_zone_id BIGINT NOT NULL,
    label NVARCHAR(250) NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (postal_zone_id) REFERENCES [src].[postal_zone] (id)
);

CREATE TABLE [src].[consent_type] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[customer_consent] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    consent_type_id BIGINT NOT NULL,
    granted BIGINT NOT NULL,
    updated_date DATE NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (consent_type_id) REFERENCES [src].[consent_type] (id)
);

CREATE TABLE [src].[customer_segment] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[customer_segment_membership] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    customer_segment_id BIGINT NOT NULL,
    effective_date DATE NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (customer_segment_id) REFERENCES [src].[customer_segment] (id)
);

CREATE TABLE [src].[account_note] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    employee_id BIGINT NOT NULL,
    note_date DATE NOT NULL,
    note NVARCHAR(250) NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (employee_id) REFERENCES [src].[employee] (id)
);

CREATE TABLE [src].[product_family] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[product] (
    id BIGINT NOT NULL PRIMARY KEY,
    product_family_id BIGINT NOT NULL,
    sku NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (product_family_id) REFERENCES [src].[product_family] (id)
);

CREATE TABLE [src].[service_tier] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[plan] (
    id BIGINT NOT NULL PRIMARY KEY,
    product_id BIGINT NOT NULL,
    service_tier_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    download_mbps BIGINT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES [src].[product] (id),
    FOREIGN KEY (service_tier_id) REFERENCES [src].[service_tier] (id)
);

CREATE TABLE [src].[plan_price] (
    id BIGINT NOT NULL PRIMARY KEY,
    plan_id BIGINT NOT NULL,
    effective_date DATE NOT NULL,
    monthly_cents BIGINT NOT NULL,
    FOREIGN KEY (plan_id) REFERENCES [src].[plan] (id)
);

CREATE TABLE [src].[device_model] (
    id BIGINT NOT NULL PRIMARY KEY,
    product_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (product_id) REFERENCES [src].[product] (id)
);

CREATE TABLE [src].[plan_device] (
    id BIGINT NOT NULL PRIMARY KEY,
    plan_id BIGINT NOT NULL,
    device_model_id BIGINT NOT NULL,
    quantity BIGINT NOT NULL,
    FOREIGN KEY (plan_id) REFERENCES [src].[plan] (id),
    FOREIGN KEY (device_model_id) REFERENCES [src].[device_model] (id)
);

CREATE TABLE [src].[offer] (
    id BIGINT NOT NULL PRIMARY KEY,
    name NVARCHAR(250) NOT NULL,
    starts_on DATE NOT NULL,
    ends_on DATE NOT NULL,
    discount_cents BIGINT NOT NULL
);

CREATE TABLE [src].[offer_plan] (
    id BIGINT NOT NULL PRIMARY KEY,
    offer_id BIGINT NOT NULL,
    plan_id BIGINT NOT NULL,
    FOREIGN KEY (offer_id) REFERENCES [src].[offer] (id),
    FOREIGN KEY (plan_id) REFERENCES [src].[plan] (id)
);

CREATE TABLE [src].[service_feature] (
    id BIGINT NOT NULL PRIMARY KEY,
    product_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    availability NVARCHAR(250) NOT NULL,
    FOREIGN KEY (product_id) REFERENCES [src].[product] (id)
);

CREATE TABLE [src].[sales_channel] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[lead_status] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[lead] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    sales_channel_id BIGINT NOT NULL,
    lead_status_id BIGINT NOT NULL,
    created_date DATE NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (sales_channel_id) REFERENCES [src].[sales_channel] (id),
    FOREIGN KEY (lead_status_id) REFERENCES [src].[lead_status] (id)
);

CREATE TABLE [src].[quote] (
    id BIGINT NOT NULL PRIMARY KEY,
    lead_id BIGINT NOT NULL,
    plan_id BIGINT NOT NULL,
    created_date DATE NOT NULL,
    expires_date DATE NOT NULL,
    quoted_monthly_cents BIGINT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES [src].[lead] (id),
    FOREIGN KEY (plan_id) REFERENCES [src].[plan] (id)
);

CREATE TABLE [src].[quote_line] (
    id BIGINT NOT NULL PRIMARY KEY,
    quote_id BIGINT NOT NULL,
    product_id BIGINT NOT NULL,
    quantity BIGINT NOT NULL,
    unit_cents BIGINT NOT NULL,
    FOREIGN KEY (quote_id) REFERENCES [src].[quote] (id),
    FOREIGN KEY (product_id) REFERENCES [src].[product] (id)
);

CREATE TABLE [src].[order_status] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[sales_order] (
    id BIGINT NOT NULL PRIMARY KEY,
    quote_id BIGINT NOT NULL,
    customer_id BIGINT NOT NULL,
    sales_channel_id BIGINT NOT NULL,
    order_status_id BIGINT NOT NULL,
    order_date DATE NOT NULL,
    FOREIGN KEY (quote_id) REFERENCES [src].[quote] (id),
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (sales_channel_id) REFERENCES [src].[sales_channel] (id),
    FOREIGN KEY (order_status_id) REFERENCES [src].[order_status] (id)
);

CREATE TABLE [src].[sales_order_line] (
    id BIGINT NOT NULL PRIMARY KEY,
    sales_order_id BIGINT NOT NULL,
    plan_id BIGINT NOT NULL,
    product_id BIGINT NOT NULL,
    quantity BIGINT NOT NULL,
    unit_cents BIGINT NOT NULL,
    FOREIGN KEY (sales_order_id) REFERENCES [src].[sales_order] (id),
    FOREIGN KEY (plan_id) REFERENCES [src].[plan] (id),
    FOREIGN KEY (product_id) REFERENCES [src].[product] (id)
);

CREATE TABLE [src].[order_status_event] (
    id BIGINT NOT NULL PRIMARY KEY,
    sales_order_id BIGINT NOT NULL,
    order_status_id BIGINT NOT NULL,
    event_date DATE NOT NULL,
    FOREIGN KEY (sales_order_id) REFERENCES [src].[sales_order] (id),
    FOREIGN KEY (order_status_id) REFERENCES [src].[order_status] (id)
);

CREATE TABLE [src].[order_discount] (
    id BIGINT NOT NULL PRIMARY KEY,
    sales_order_line_id BIGINT NOT NULL,
    offer_id BIGINT NOT NULL,
    discount_cents BIGINT NOT NULL,
    FOREIGN KEY (sales_order_line_id) REFERENCES [src].[sales_order_line] (id),
    FOREIGN KEY (offer_id) REFERENCES [src].[offer] (id)
);

CREATE TABLE [src].[subscription_status] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[subscription] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    sales_order_id BIGINT NOT NULL,
    plan_id BIGINT NOT NULL,
    subscription_status_id BIGINT NOT NULL,
    active_date DATE NOT NULL,
    cancel_date DATE NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (sales_order_id) REFERENCES [src].[sales_order] (id),
    FOREIGN KEY (plan_id) REFERENCES [src].[plan] (id),
    FOREIGN KEY (subscription_status_id) REFERENCES [src].[subscription_status] (id)
);

CREATE TABLE [src].[subscription_event] (
    id BIGINT NOT NULL PRIMARY KEY,
    subscription_id BIGINT NOT NULL,
    subscription_status_id BIGINT NOT NULL,
    event_date DATE NOT NULL,
    FOREIGN KEY (subscription_id) REFERENCES [src].[subscription] (id),
    FOREIGN KEY (subscription_status_id) REFERENCES [src].[subscription_status] (id)
);

CREATE TABLE [src].[appointment_type] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[appointment] (
    id BIGINT NOT NULL PRIMARY KEY,
    subscription_id BIGINT NOT NULL,
    appointment_type_id BIGINT NOT NULL,
    scheduled_date DATE NOT NULL,
    completed_date DATE NOT NULL,
    FOREIGN KEY (subscription_id) REFERENCES [src].[subscription] (id),
    FOREIGN KEY (appointment_type_id) REFERENCES [src].[appointment_type] (id)
);

CREATE TABLE [src].[work_order_status] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[work_order] (
    id BIGINT NOT NULL PRIMARY KEY,
    appointment_id BIGINT NOT NULL,
    site_id BIGINT NOT NULL,
    work_order_status_id BIGINT NOT NULL,
    opened_date DATE NOT NULL,
    closed_date DATE NOT NULL,
    FOREIGN KEY (appointment_id) REFERENCES [src].[appointment] (id),
    FOREIGN KEY (site_id) REFERENCES [src].[site] (id),
    FOREIGN KEY (work_order_status_id) REFERENCES [src].[work_order_status] (id)
);

CREATE TABLE [src].[technician_assignment] (
    id BIGINT NOT NULL PRIMARY KEY,
    work_order_id BIGINT NOT NULL,
    employee_id BIGINT NOT NULL,
    assigned_date DATE NOT NULL,
    FOREIGN KEY (work_order_id) REFERENCES [src].[work_order] (id),
    FOREIGN KEY (employee_id) REFERENCES [src].[employee] (id)
);

CREATE TABLE [src].[installation_check] (
    id BIGINT NOT NULL PRIMARY KEY,
    work_order_id BIGINT NOT NULL,
    checked_date DATE NOT NULL,
    check_name NVARCHAR(250) NOT NULL,
    passed BIGINT NOT NULL,
    FOREIGN KEY (work_order_id) REFERENCES [src].[work_order] (id)
);

CREATE TABLE [src].[activation_event] (
    id BIGINT NOT NULL PRIMARY KEY,
    subscription_id BIGINT NOT NULL,
    activation_date DATE NOT NULL,
    result NVARCHAR(250) NOT NULL,
    FOREIGN KEY (subscription_id) REFERENCES [src].[subscription] (id)
);

CREATE TABLE [src].[billing_cycle] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[tax_code] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    rate_bps BIGINT NOT NULL
);

CREATE TABLE [src].[invoice_status] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[invoice] (
    id BIGINT NOT NULL PRIMARY KEY,
    subscription_id BIGINT NOT NULL,
    customer_id BIGINT NOT NULL,
    billing_cycle_id BIGINT NOT NULL,
    tax_code_id BIGINT NOT NULL,
    invoice_status_id BIGINT NOT NULL,
    invoice_date DATE NOT NULL,
    due_date DATE NOT NULL,
    FOREIGN KEY (subscription_id) REFERENCES [src].[subscription] (id),
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (billing_cycle_id) REFERENCES [src].[billing_cycle] (id),
    FOREIGN KEY (tax_code_id) REFERENCES [src].[tax_code] (id),
    FOREIGN KEY (invoice_status_id) REFERENCES [src].[invoice_status] (id)
);

CREATE TABLE [src].[invoice_line] (
    id BIGINT NOT NULL PRIMARY KEY,
    invoice_id BIGINT NOT NULL,
    plan_id BIGINT NOT NULL,
    product_id BIGINT NOT NULL,
    subtotal_cents BIGINT NOT NULL,
    tax_cents BIGINT NOT NULL,
    FOREIGN KEY (invoice_id) REFERENCES [src].[invoice] (id),
    FOREIGN KEY (plan_id) REFERENCES [src].[plan] (id),
    FOREIGN KEY (product_id) REFERENCES [src].[product] (id)
);

CREATE TABLE [src].[payment_method] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[payment] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    payment_method_id BIGINT NOT NULL,
    payment_date DATE NOT NULL,
    amount_cents BIGINT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (payment_method_id) REFERENCES [src].[payment_method] (id)
);

CREATE TABLE [src].[payment_allocation] (
    id BIGINT NOT NULL PRIMARY KEY,
    payment_id BIGINT NOT NULL,
    invoice_id BIGINT NOT NULL,
    applied_cents BIGINT NOT NULL,
    FOREIGN KEY (payment_id) REFERENCES [src].[payment] (id),
    FOREIGN KEY (invoice_id) REFERENCES [src].[invoice] (id)
);

CREATE TABLE [src].[credit_reason] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[credit_memo] (
    id BIGINT NOT NULL PRIMARY KEY,
    invoice_id BIGINT NOT NULL,
    credit_reason_id BIGINT NOT NULL,
    memo_date DATE NOT NULL,
    credit_cents BIGINT NOT NULL,
    FOREIGN KEY (invoice_id) REFERENCES [src].[invoice] (id),
    FOREIGN KEY (credit_reason_id) REFERENCES [src].[credit_reason] (id)
);

CREATE TABLE [src].[ticket_category] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[ticket_priority] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[ticket_status] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[support_ticket] (
    id BIGINT NOT NULL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    subscription_id BIGINT NOT NULL,
    ticket_category_id BIGINT NOT NULL,
    ticket_priority_id BIGINT NOT NULL,
    ticket_status_id BIGINT NOT NULL,
    opened_date DATE NOT NULL,
    opened_at NVARCHAR(250) NOT NULL,
    resolved_at NVARCHAR(250) NULL,
    resolution_minutes BIGINT NULL,
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id),
    FOREIGN KEY (subscription_id) REFERENCES [src].[subscription] (id),
    FOREIGN KEY (ticket_category_id) REFERENCES [src].[ticket_category] (id),
    FOREIGN KEY (ticket_priority_id) REFERENCES [src].[ticket_priority] (id),
    FOREIGN KEY (ticket_status_id) REFERENCES [src].[ticket_status] (id)
);

CREATE TABLE [src].[ticket_event] (
    id BIGINT NOT NULL PRIMARY KEY,
    support_ticket_id BIGINT NOT NULL,
    ticket_status_id BIGINT NOT NULL,
    event_at NVARCHAR(250) NOT NULL,
    FOREIGN KEY (support_ticket_id) REFERENCES [src].[support_ticket] (id),
    FOREIGN KEY (ticket_status_id) REFERENCES [src].[ticket_status] (id)
);

CREATE TABLE [src].[ticket_note] (
    id BIGINT NOT NULL PRIMARY KEY,
    support_ticket_id BIGINT NOT NULL,
    employee_id BIGINT NOT NULL,
    note NVARCHAR(250) NOT NULL,
    FOREIGN KEY (support_ticket_id) REFERENCES [src].[support_ticket] (id),
    FOREIGN KEY (employee_id) REFERENCES [src].[employee] (id)
);

CREATE TABLE [src].[resolution_code] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[ticket_resolution] (
    id BIGINT NOT NULL PRIMARY KEY,
    support_ticket_id BIGINT NOT NULL,
    resolution_code_id BIGINT NOT NULL,
    employee_id BIGINT NOT NULL,
    resolved_at NVARCHAR(250) NOT NULL,
    FOREIGN KEY (support_ticket_id) REFERENCES [src].[support_ticket] (id),
    FOREIGN KEY (resolution_code_id) REFERENCES [src].[resolution_code] (id),
    FOREIGN KEY (employee_id) REFERENCES [src].[employee] (id)
);

CREATE TABLE [src].[satisfaction_response] (
    id BIGINT NOT NULL PRIMARY KEY,
    support_ticket_id BIGINT NOT NULL,
    score BIGINT NOT NULL,
    responded_date DATE NOT NULL,
    FOREIGN KEY (support_ticket_id) REFERENCES [src].[support_ticket] (id)
);

CREATE TABLE [src].[knowledge_article] (
    id BIGINT NOT NULL PRIMARY KEY,
    ticket_category_id BIGINT NOT NULL,
    title NVARCHAR(250) NOT NULL,
    revision BIGINT NOT NULL,
    FOREIGN KEY (ticket_category_id) REFERENCES [src].[ticket_category] (id)
);

CREATE TABLE [src].[network_node_type] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[network_node] (
    id BIGINT NOT NULL PRIMARY KEY,
    site_id BIGINT NOT NULL,
    network_node_type_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (site_id) REFERENCES [src].[site] (id),
    FOREIGN KEY (network_node_type_id) REFERENCES [src].[network_node_type] (id)
);

CREATE TABLE [src].[network_link] (
    id BIGINT NOT NULL PRIMARY KEY,
    upstream_node_id BIGINT NOT NULL,
    downstream_node_id BIGINT NOT NULL,
    capacity_mbps BIGINT NOT NULL,
    FOREIGN KEY (upstream_node_id) REFERENCES [src].[network_node] (id),
    FOREIGN KEY (downstream_node_id) REFERENCES [src].[network_node] (id)
);

CREATE TABLE [src].[device_status] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[network_device] (
    id BIGINT NOT NULL PRIMARY KEY,
    network_node_id BIGINT NOT NULL,
    device_model_id BIGINT NOT NULL,
    device_status_id BIGINT NOT NULL,
    asset_tag NVARCHAR(250) NOT NULL,
    FOREIGN KEY (network_node_id) REFERENCES [src].[network_node] (id),
    FOREIGN KEY (device_model_id) REFERENCES [src].[device_model] (id),
    FOREIGN KEY (device_status_id) REFERENCES [src].[device_status] (id)
);

CREATE TABLE [src].[outage_cause] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[service_outage] (
    id BIGINT NOT NULL PRIMARY KEY,
    network_node_id BIGINT NOT NULL,
    outage_cause_id BIGINT NOT NULL,
    start_date DATE NOT NULL,
    duration_minutes BIGINT NOT NULL,
    planned BIGINT NOT NULL,
    FOREIGN KEY (network_node_id) REFERENCES [src].[network_node] (id),
    FOREIGN KEY (outage_cause_id) REFERENCES [src].[outage_cause] (id)
);

CREATE TABLE [src].[outage_impact] (
    id BIGINT NOT NULL PRIMARY KEY,
    service_outage_id BIGINT NOT NULL,
    customer_id BIGINT NOT NULL,
    affected_minutes BIGINT NOT NULL,
    FOREIGN KEY (service_outage_id) REFERENCES [src].[service_outage] (id),
    FOREIGN KEY (customer_id) REFERENCES [src].[customer] (id)
);

CREATE TABLE [src].[network_maintenance] (
    id BIGINT NOT NULL PRIMARY KEY,
    network_node_id BIGINT NOT NULL,
    work_date DATE NOT NULL,
    job_name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (network_node_id) REFERENCES [src].[network_node] (id)
);

CREATE TABLE [src].[telemetry_daily] (
    id BIGINT NOT NULL PRIMARY KEY,
    network_node_id BIGINT NOT NULL,
    sample_date DATE NOT NULL,
    monitored_minutes BIGINT NOT NULL,
    downtime_minutes BIGINT NOT NULL,
    FOREIGN KEY (network_node_id) REFERENCES [src].[network_node] (id)
);

CREATE TABLE [src].[supplier] (
    id BIGINT NOT NULL PRIMARY KEY,
    name NVARCHAR(250) NOT NULL,
    lead_time_days BIGINT NOT NULL
);

CREATE TABLE [src].[warehouse] (
    id BIGINT NOT NULL PRIMARY KEY,
    region_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    FOREIGN KEY (region_id) REFERENCES [src].[region] (id)
);

CREATE TABLE [src].[inventory_item] (
    id BIGINT NOT NULL PRIMARY KEY,
    device_model_id BIGINT NOT NULL,
    sku NVARCHAR(250) NOT NULL,
    unit_cost_cents BIGINT NOT NULL,
    FOREIGN KEY (device_model_id) REFERENCES [src].[device_model] (id)
);

CREATE TABLE [src].[purchase_order] (
    id BIGINT NOT NULL PRIMARY KEY,
    supplier_id BIGINT NOT NULL,
    warehouse_id BIGINT NOT NULL,
    placed_date DATE NOT NULL,
    FOREIGN KEY (supplier_id) REFERENCES [src].[supplier] (id),
    FOREIGN KEY (warehouse_id) REFERENCES [src].[warehouse] (id)
);

CREATE TABLE [src].[purchase_order_line] (
    id BIGINT NOT NULL PRIMARY KEY,
    purchase_order_id BIGINT NOT NULL,
    inventory_item_id BIGINT NOT NULL,
    ordered_qty BIGINT NOT NULL,
    unit_cost_cents BIGINT NOT NULL,
    FOREIGN KEY (purchase_order_id) REFERENCES [src].[purchase_order] (id),
    FOREIGN KEY (inventory_item_id) REFERENCES [src].[inventory_item] (id)
);

CREATE TABLE [src].[goods_receipt] (
    id BIGINT NOT NULL PRIMARY KEY,
    purchase_order_id BIGINT NOT NULL,
    received_date DATE NOT NULL,
    FOREIGN KEY (purchase_order_id) REFERENCES [src].[purchase_order] (id)
);

CREATE TABLE [src].[goods_receipt_line] (
    id BIGINT NOT NULL PRIMARY KEY,
    goods_receipt_id BIGINT NOT NULL,
    purchase_order_line_id BIGINT NOT NULL,
    received_qty BIGINT NOT NULL,
    FOREIGN KEY (goods_receipt_id) REFERENCES [src].[goods_receipt] (id),
    FOREIGN KEY (purchase_order_line_id) REFERENCES [src].[purchase_order_line] (id)
);

CREATE TABLE [src].[stock_movement_type] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[stock_movement] (
    id BIGINT NOT NULL PRIMARY KEY,
    warehouse_id BIGINT NOT NULL,
    inventory_item_id BIGINT NOT NULL,
    stock_movement_type_id BIGINT NOT NULL,
    movement_date DATE NOT NULL,
    qty_delta BIGINT NOT NULL,
    FOREIGN KEY (warehouse_id) REFERENCES [src].[warehouse] (id),
    FOREIGN KEY (inventory_item_id) REFERENCES [src].[inventory_item] (id),
    FOREIGN KEY (stock_movement_type_id) REFERENCES [src].[stock_movement_type] (id)
);

CREATE TABLE [src].[inventory_balance] (
    id BIGINT NOT NULL PRIMARY KEY,
    warehouse_id BIGINT NOT NULL,
    inventory_item_id BIGINT NOT NULL,
    as_of_date DATE NOT NULL,
    opening_qty BIGINT NOT NULL,
    on_hand_qty BIGINT NOT NULL,
    FOREIGN KEY (warehouse_id) REFERENCES [src].[warehouse] (id),
    FOREIGN KEY (inventory_item_id) REFERENCES [src].[inventory_item] (id)
);

CREATE TABLE [src].[campaign_channel] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[campaign] (
    id BIGINT NOT NULL PRIMARY KEY,
    campaign_channel_id BIGINT NOT NULL,
    name NVARCHAR(250) NOT NULL,
    starts_on DATE NOT NULL,
    ends_on DATE NOT NULL,
    FOREIGN KEY (campaign_channel_id) REFERENCES [src].[campaign_channel] (id)
);

CREATE TABLE [src].[campaign_market] (
    id BIGINT NOT NULL PRIMARY KEY,
    campaign_id BIGINT NOT NULL,
    market_id BIGINT NOT NULL,
    FOREIGN KEY (campaign_id) REFERENCES [src].[campaign] (id),
    FOREIGN KEY (market_id) REFERENCES [src].[market] (id)
);

CREATE TABLE [src].[campaign_lead] (
    id BIGINT NOT NULL PRIMARY KEY,
    campaign_id BIGINT NOT NULL,
    lead_id BIGINT NOT NULL,
    attributed_date DATE NOT NULL,
    FOREIGN KEY (campaign_id) REFERENCES [src].[campaign] (id),
    FOREIGN KEY (lead_id) REFERENCES [src].[lead] (id)
);

CREATE TABLE [src].[marketing_event_type] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[marketing_event] (
    id BIGINT NOT NULL PRIMARY KEY,
    campaign_lead_id BIGINT NOT NULL,
    marketing_event_type_id BIGINT NOT NULL,
    event_date DATE NOT NULL,
    FOREIGN KEY (campaign_lead_id) REFERENCES [src].[campaign_lead] (id),
    FOREIGN KEY (marketing_event_type_id) REFERENCES [src].[marketing_event_type] (id)
);

CREATE TABLE [src].[survey_template] (
    id BIGINT NOT NULL PRIMARY KEY,
    code NVARCHAR(250) NOT NULL,
    name NVARCHAR(250) NOT NULL
);

CREATE TABLE [src].[survey_question] (
    id BIGINT NOT NULL PRIMARY KEY,
    survey_template_id BIGINT NOT NULL,
    prompt NVARCHAR(250) NOT NULL,
    sort_order BIGINT NOT NULL,
    FOREIGN KEY (survey_template_id) REFERENCES [src].[survey_template] (id)
);

CREATE TABLE [src].[survey_invitation] (
    id BIGINT NOT NULL PRIMARY KEY,
    survey_template_id BIGINT NOT NULL,
    subscription_id BIGINT NOT NULL,
    invited_date DATE NOT NULL,
    FOREIGN KEY (survey_template_id) REFERENCES [src].[survey_template] (id),
    FOREIGN KEY (subscription_id) REFERENCES [src].[subscription] (id)
);

CREATE TABLE [src].[survey_answer] (
    id BIGINT NOT NULL PRIMARY KEY,
    survey_invitation_id BIGINT NOT NULL,
    survey_question_id BIGINT NOT NULL,
    answer_date DATE NOT NULL,
    rating BIGINT NOT NULL,
    FOREIGN KEY (survey_invitation_id) REFERENCES [src].[survey_invitation] (id),
    FOREIGN KEY (survey_question_id) REFERENCES [src].[survey_question] (id)
);

COMMIT TRANSACTION;
