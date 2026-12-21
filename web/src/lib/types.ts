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
