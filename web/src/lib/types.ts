export interface EtaBreakdown {
  eta_minutes: number;
  prep_minutes: number;
  distance_km: number | null;
  minutes_per_km: number;
  travel_minutes: number;
  location_source: "request_coords" | "profile_coords" | "city_center" | "fallback";
  location_label: string;
  summary: string;
}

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
  is_open_now?: boolean;
  open_status_reason?: string;
  price_band: number;
  estimated_eta_minutes?: number | null;
  eta_breakdown?: EtaBreakdown | null;
}

export interface RestaurantListResponse {
  items: Restaurant[];
  total: number;
  limit: number;
  offset: number;
  has_more?: boolean;
  cities: string[];
  location_used?: string | null;
  note?: string | null;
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
  excluded: Array<{
    dish_id: string;
    name: string;
    violations?: Array<{ code: string; reason: string; detail: string }>;
  }>;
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
  eta_breakdown?: EtaBreakdown | null;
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
  eta_breakdown?: EtaBreakdown | null;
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

export interface UserProfile {
  user_id: string;
  email: string;
  display_name: string | null;
  city: string;
  address: string;
  diet: "veg" | "jain" | "eggetarian" | "nonveg";
  allergens: string[];
  default_budget_paise: number;
  is_eval: boolean;
}

export interface AuthSessionResponse {
  user: UserProfile;
  csrf_token: string;
}

export interface FullProfile {
  user_id: string;
  email: string;
  display_name: string | null;
  address: string;
  city: string;
  lat: number | null;
  lng: number | null;
  diet: "veg" | "jain" | "eggetarian" | "nonveg";
  allergens: string[];
  default_budget_rupees: number;
  default_budget_paise: number;
  is_eval: boolean;
}

export interface ProfileUpdateResponse {
  profile: FullProfile;
  safety_constraints_changed: boolean;
  invalidated_previews: number;
}

export interface McpTokenMeta {
  id: string;
  label: string;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  active: boolean;
}

export interface McpTokenCreateResponse {
  token_meta: McpTokenMeta;
  token: string;
  token_prefix: string;
  warning: string;
}

export interface McpClientConfigs {
  mcp_url: string;
  cursor_json: string;
  claude_desktop_json: string;
  inspector_command: string;
  curl_command: string;
}
