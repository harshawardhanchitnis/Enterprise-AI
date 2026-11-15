# WideWorldImporters warehouse contract

These team-authored definitions describe the selected tables restored from Microsoft's public sample.
The sandbox combines two separate databases; it is not a live customer warehouse.

## Grain and identity

`WideWorldImportersDW.Fact.Sale` is copied as `Fact_Sale`. Each row is a sale line, identified by
`Sale Key`. Transactional `Invoices` holds invoices and has a different count. `WWI Invoice ID` is an
invoice reference; it is not the sale-line key.

Warehouse `City Key` joins `Fact_Sale` to `Dimension_City.City Key`. It is a surrogate dimension key,
not `Cities.CityID` in the transactional database. Equal integers do not establish a relationship.
`Invoice Date Key` joins to `Dimension_Date.Date`; `Delivery Date Key` is a separate date role.
Do not substitute delivery date when the question asks about invoice date.

## Sales, tax and profit

Sales excluding tax uses `Fact_Sale.Total Excluding Tax`. Tax uses `Tax Amount`; sales including tax
uses `Total Including Tax`. The latter should equal the former plus tax to normal currency rounding.
Profit uses the stored `Profit` column. Do not infer a different profit definition from the tax amount.
The original transactional invoice-line `ExtendedPrice` includes tax; it is not excluding-tax revenue.
Metric results retain the source's monetary units; no currency conversion is performed.

## Coverage and investigation

Only Fact.Sale, Dimension.City and Dimension.Date are restored from the warehouse backup. Other graph
definitions do not establish queryable rows. This historical sample is not expected to arrive daily;
there is no fabricated job history, refresh timestamp or live-freshness promise.

Run the quality checks before comparing reports. Investigate missing/duplicate keys and monetary NULLs,
then the warehouse foreign-key joins and tax reconciliation. Compare an affected report's measure,
filters and date role with the source query. A potential report dependency is not proof of a bad total.
For dated metrics the API's start and end dates are inclusive. For natural-language SQL, retain the
requested calendar period and do not add a filter absent from the question.
