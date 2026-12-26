import { LandingHero } from "@/components/LandingHero";
import { RestaurantList } from "@/components/RestaurantList";

export default function HomePage() {
  return (
    <main className="min-h-screen">
      <LandingHero />
      <RestaurantList />
    </main>
  );
}
