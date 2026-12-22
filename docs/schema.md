# Twiggy Genie Database Schema

> Generated directly from SQLAlchemy `Base.metadata` via `uv run python -m backend.app.db.schema_diagram`.

Total tables: **17**

## Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o| profiles : "user_id"
    users ||--o{ tokens : "user_id"
    restaurants ||--o{ dishes : "restaurant_id"
    restaurants ||--o{ carts : "restaurant_id"
    users ||--o| carts : "user_id"
    carts ||--o{ cart_items : "cart_id"
    dishes ||--o{ cart_items : "dish_id"
    users ||--o{ confirmations : "user_id"
    confirmations ||--o| orders : "confirmation_id"
    restaurants ||--o{ orders : "restaurant_id"
    users ||--o{ orders : "user_id"
    dishes ||--o{ order_items : "dish_id"
    orders ||--o{ order_items : "order_id"
    orders ||--o{ order_events : "order_id"
    users ||--o{ chat_sessions : "user_id"
    chat_sessions ||--o{ messages : "session_id"
    dishes ||--o{ group_order_items : "dish_id"
    group_orders ||--o{ group_order_items : "group_order_id"
    orders ||--o{ group_orders : "order_id"
    restaurants ||--o{ group_orders : "restaurant_id"
    users ||--o{ group_orders : "host_user_id"

    users {
        string id PK
        string email UK
        string password_hash
        boolean is_eval
        datetime created_at
        datetime updated_at
    }
    profiles {
        string id PK
        string user_id FK
        string display_name
        string address
        string city
        float lat
        float lng
        string diet
        json allergens
        int default_budget_paise
        datetime preference_cleared_at
        datetime updated_at
    }
    tokens {
        string id PK
        string user_id FK
        string token_hash UK
        string label
        datetime expires_at
        datetime revoked_at
        datetime created_at
    }
    restaurants {
        string id PK
        string name
        string city
        string cuisine
        string description
        float lat
        float lng
        float rating
        string open_hours
        boolean is_open
        int price_band
    }
    dishes {
        string id PK
        string restaurant_id FK
        string name
        string veg_type
        boolean jain_friendly
        int spice_level
        json allergens
        int price_paise
        int prep_minutes
        float rating
    }
    carts {
        string id PK
        string user_id FK
        string restaurant_id FK
        datetime updated_at
    }
    cart_items {
        string id PK
        string cart_id FK
        string dish_id FK
        int quantity
        int unit_price_paise
    }
    confirmations {
        string id PK
        string user_id FK
        string cart_hash
        int total_paise
        boolean requires_high_value_confirm
        string idempotency_key
        datetime expires_at
        datetime used_at
        datetime created_at
    }
    orders {
        string id PK
        string user_id FK
        string restaurant_id FK
        string confirmation_id FK
        string status
        string delivery_address
        int subtotal_paise
        int delivery_fee_paise
        int total_paise
        int eta_minutes
        boolean high_value_confirmed
        datetime placed_at
        datetime updated_at
        datetime cancelled_at
    }
    order_items {
        string id PK
        string order_id FK
        string dish_id FK
        string dish_name
        int quantity
        int unit_price_paise
        int line_total_paise
    }
    order_events {
        string id PK
        string order_id FK
        string status
        string note
        datetime occurred_at
    }
    chat_sessions {
        string id PK
        string user_id FK
        string title
        json session_constraints
        datetime created_at
        datetime updated_at
    }
    messages {
        string id PK
        string session_id FK
        string role
        string content
        json tool_trace
        datetime created_at
    }
    group_order_items {
        string id PK
        string group_order_id FK
        string participant_name
        string participant_role
        string diet_checked
        json allergens_checked
        string dish_id FK
        string dish_name
        int quantity
        int unit_price_paise
        datetime created_at
    }
    group_orders {
        string id PK
        string host_user_id FK
        string token_hash UK
        string restaurant_id FK
        string status
        datetime expires_at
        datetime revoked_at
        string order_id FK
        datetime created_at
    }
    langgraph_checkpoint_writes {
        string thread_id PK
        string checkpoint_ns PK
        string checkpoint_id PK
        string task_id PK
        int write_idx PK
        string channel
        string value_type
        string value_blob
        string task_path
    }
    langgraph_checkpoints {
        string thread_id PK
        string checkpoint_ns PK
        string checkpoint_id PK
        string parent_checkpoint_id
        string checkpoint_type
        string checkpoint_blob
        string metadata_type
        string metadata_blob
        datetime created_at
    }
```

## Tables, Foreign Keys, Constraints & Indexes

| Table | Columns | Foreign Keys (`ON DELETE`) | Check & Unique Constraints | Indexes |
| --- | ---: | --- | --- | --- |
| `users` | 6 | - | - | `ix_users_email` |
| `profiles` | 12 | `user_id` -> `users.id` (CASCADE) | `ck_profiles_non_negative_budget`, `ck_profiles_valid_diet`, `uq_profiles_user_id` | `ix_profiles_city` |
| `tokens` | 7 | `user_id` -> `users.id` (CASCADE) | - | `ix_tokens_token_hash`, `ix_tokens_user_id` |
| `restaurants` | 11 | - | `ck_restaurants_price_band_range`, `ck_restaurants_rating_range` | `ix_restaurants_city`, `ix_restaurants_city_cuisine_open`, `ix_restaurants_city_rating`, `ix_restaurants_cuisine`, `ix_restaurants_is_open`, `ix_restaurants_name`, `ix_restaurants_rating` |
| `dishes` | 10 | `restaurant_id` -> `restaurants.id` (CASCADE) | `ck_dishes_positive_prep`, `ck_dishes_positive_price`, `ck_dishes_rating_range`, `ck_dishes_spice_range`, `ck_dishes_valid_veg_type` | `ix_dishes_jain_friendly`, `ix_dishes_name`, `ix_dishes_price_paise`, `ix_dishes_restaurant_diet_price`, `ix_dishes_restaurant_id`, `ix_dishes_veg_type` |
| `carts` | 4 | `restaurant_id` -> `restaurants.id` (SET NULL), `user_id` -> `users.id` (CASCADE) | `uq_carts_user_id` | `ix_carts_restaurant_id` |
| `cart_items` | 5 | `cart_id` -> `carts.id` (CASCADE), `dish_id` -> `dishes.id` (CASCADE) | `ck_cart_items_positive_quantity`, `ck_cart_items_positive_unit_price`, `cart_dish` | `ix_cart_items_cart_id`, `ix_cart_items_dish_id` |
| `confirmations` | 9 | `user_id` -> `users.id` (CASCADE) | `ck_confirmations_non_negative_total`, `user_idempotency` | `ix_confirmations_expires_at`, `ix_confirmations_user_expires`, `ix_confirmations_user_id` |
| `orders` | 14 | `confirmation_id` -> `confirmations.id` (RESTRICT), `restaurant_id` -> `restaurants.id` (RESTRICT), `user_id` -> `users.id` (CASCADE) | `ck_orders_non_negative_delivery_fee`, `ck_orders_non_negative_subtotal`, `ck_orders_non_negative_total`, `ck_orders_positive_eta`, `ck_orders_valid_status`, `uq_orders_confirmation_id` | `ix_orders_placed_at`, `ix_orders_restaurant_id`, `ix_orders_status`, `ix_orders_user_id`, `ix_orders_user_placed` |
| `order_items` | 7 | `dish_id` -> `dishes.id` (RESTRICT), `order_id` -> `orders.id` (CASCADE) | `ck_order_items_positive_line_total`, `ck_order_items_positive_quantity`, `ck_order_items_positive_unit_price` | `ix_order_items_dish_id`, `ix_order_items_order_id` |
| `order_events` | 5 | `order_id` -> `orders.id` (CASCADE) | - | `ix_order_events_order_id`, `ix_order_events_order_occurred` |
| `chat_sessions` | 6 | `user_id` -> `users.id` (CASCADE) | - | `ix_chat_sessions_user_id`, `ix_chat_sessions_user_updated` |
| `messages` | 6 | `session_id` -> `chat_sessions.id` (CASCADE) | `ck_messages_valid_role` | `ix_messages_session_created`, `ix_messages_session_id` |
| `group_order_items` | 11 | `dish_id` -> `dishes.id` (CASCADE), `group_order_id` -> `group_orders.id` (CASCADE) | `ck_group_order_items_positive_group_quantity`, `ck_group_order_items_positive_group_unit_price`, `ck_group_order_items_valid_participant_role` | `ix_group_order_items_dish_id`, `ix_group_order_items_group_order_id` |
| `group_orders` | 9 | `host_user_id` -> `users.id` (CASCADE), `order_id` -> `orders.id` (SET NULL), `restaurant_id` -> `restaurants.id` (SET NULL) | `ck_group_orders_valid_group_status` | `ix_group_orders_host_created`, `ix_group_orders_host_user_id`, `ix_group_orders_restaurant_id`, `ix_group_orders_token_hash` |
| `langgraph_checkpoint_writes` | 9 | - | - | - |
| `langgraph_checkpoints` | 9 | - | - | `ix_lg_checkpoints_thread_ns` |
