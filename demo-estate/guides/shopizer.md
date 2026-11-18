# Shopizer onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-18` from the pinned Java checkout and the files below. The guide describes static code. No data owner has approved it yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

The upstream README introduces the headless commerce backend. This checkout indexes the order feature. Start with `OrderApi` under `sm-shop` to orient yourself. Follow the facade and service into the order repository before deciding what the API reads or changes. Open the JPA entities under `sm-core-model` when you need a database name or join.

Sources: Shopizer `README.md` (pinned Git tree), `config/settings.yaml` (shopizer source), `sm-shop/src/main/java/com/salesmanager/shop/store/api/v1/order/OrderApi.java`.

## Naming and package conventions

`sm-shop` houses the HTTP API and the order facade. `sm-core` houses `OrderServiceImpl` and the order repositories. `sm-core-model` holds persistent entities. Read `@Table` for the SQL name and `@JoinColumn` for the key. `Order` maps to `ORDERS`. Order products, total components and status history map to `ORDER_PRODUCT`, `ORDER_TOTAL` and `ORDER_STATUS_HISTORY`. The child mappings use `ORDER_ID`.

Sources: `sm-shop/src/main/java/com/salesmanager/shop/store/api/v1/order/OrderApi.java`, `sm-core/src/main/java/com/salesmanager/core/business/services/order/OrderServiceImpl.java`, `sm-core-model/src/main/java/com/salesmanager/core/model/order/Order.java`, `OrderTotal.java`, `orderproduct/OrderProduct.java`, `orderstatus/OrderStatusHistory.java`.

## Where the main request flows live

For the staff list, start at `GET /api/v1/private/orders`. That `OrderApi.list` overload collects search fields and page settings into `OrderCriteria` and passes the merchant store to `OrderFacadeImpl.getReadableOrderList`. Continue through `OrderServiceImpl.getOrders` to `OrderRepositoryImpl.listOrders`. For a status change, `PUT /api/v1/private/orders/{id}/status` looks up the order in the merchant's store, converts the request body to an `OrderStatus`, and calls the facade. If the status changes, the facade creates a history entry and passes it to the service.

Sources: `sm-shop/src/main/java/com/salesmanager/shop/store/api/v1/order/OrderApi.java`, `sm-shop/src/main/java/com/salesmanager/shop/store/controller/order/facade/OrderFacadeImpl.java`, `sm-core/src/main/java/com/salesmanager/core/business/services/order/OrderServiceImpl.java`, `sm-core/src/main/java/com/salesmanager/core/business/repositories/order/OrderRepositoryImpl.java`.

## Traps that change the answer

- `OrderApi.list` is overloaded. Use the HTTP method and route to distinguish the staff list from `/api/v1/auth/orders` and `/api/v1/private/orders/customers/{id}`. Keep the merchant-store scope when tracing a lookup.
- The status update uses `OrderStatus.valueOf`. Send an enum name like `DELIVERED`. The lower-case value `delivered` is a separate representation. Repeating the current status returns before adding history.
- `ORDERS` is the order header. Joining child product or history rows can repeat that header. A status-history entry describes a change over time. Read `Order.status` for the current state.
- The order entity stores a `BigDecimal` total and a currency reference. The code has no shared all-store revenue definition here.

Sources: `sm-shop/src/main/java/com/salesmanager/shop/store/api/v1/order/OrderApi.java`, `sm-shop/src/main/java/com/salesmanager/shop/store/controller/order/facade/OrderFacadeImpl.java`, `sm-core-model/src/main/java/com/salesmanager/core/model/order/Order.java`, `orderstatus/OrderStatus.java`, `orderstatus/OrderStatusHistory.java`.

## Verification and who to ask

The capstone uses a sparse code checkout. No Shopizer sample database or running merchant store is configured here. The package and request traces above come from Java and JPA definitions. The indexed files give no merchant data owner or warehouse refresh contract. Use upstream project references for code questions and the capstone team for the scope of this sample.

Sources: `scripts/fetch_demo_estate.py` (Shopizer checkout), `config/settings.yaml` (sources and sandboxes), Shopizer `README.md` (pinned Git tree).
