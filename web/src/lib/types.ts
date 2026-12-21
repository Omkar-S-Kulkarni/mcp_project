export interface Restaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  lat: number;
  lng: number;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
}

export interface RestaurantListResponse {
  items: Restaurant[];
  total: number;
  limit: number;
  offset: number;
  cities: string[];
}

export interface CartItem {
  dish_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
}

export interface CartState {
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItem[];
  item_count: number;
  subtotal_paise: number;
}

export interface ToolTraceEntry {
  name: string;
  args: Record<string, unknown>;
  duration_ms: number;
  status: string;
  summary: string;
}

export interface PreviewLineItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
  prep_minutes: number;
}

export interface SafetyReceipt {
  diet_checked: string;
  allergens_checked: string[];
  all_passed: boolean;
  checks_passed: string[];
  excluded: Array<{ dish_id: string; name: string }>;
}

export interface OrderPreview {
  confirmation_id: string;
  expires_at: string;
  restaurant_id: string;
  restaurant_name: string;
  delivery_address: string;
  items: PreviewLineItem[];
  item_count: number;
  subtotal_paise: number;
  delivery_fee_paise: number;
  total_paise: number;
  eta_minutes: number;
  requires_high_value_confirm: boolean;
  exceeds_default_budget: boolean;
  warnings: string[];
  safety_receipt: SafetyReceipt;
}

export interface PlacedOrder {
  order_id: string;
  confirmation_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  delivery_address: string;
  subtotal_paise: number;
  delivery_fee_paise: number;
  total_paise: number;
  eta_minutes: number;
  high_value_confirmed: boolean;
}

export interface ChatResponse {
  session_id: string;
  reply: string;
  tool_trace: ToolTraceEntry[];
  pending_preview: OrderPreview | null;
  order: PlacedOrder | null;
  cart: CartState;
}
