// U.S. on-sale dates (not announcement or pre-order dates), from the maker's
// newsroom unless the link says otherwise. `models` are display names.
export const LAUNCHES = [
  { date: "2025-02-07", brand: "Samsung", label: "S25 시리즈", models: ["S25 Ultra", "S25+", "S25"], url: "https://news.samsung.com/us/samsung-galaxy-s25-series-sets-the-standard-of-ai-phone-as-a-true-ai-companion/" },
  { date: "2025-02-28", brand: "Apple", label: "iPhone 16e", models: ["iPhone 16e"], url: "https://www.apple.com/newsroom/2025/02/apple-debuts-iphone-16e-a-powerful-new-member-of-the-iphone-16-family/" },
  { date: "2025-05-30", brand: "Samsung", label: "S25 Edge", models: ["S25 Edge"], url: "https://news.samsung.com/us/meet-samsung-galaxy-s25-edge-engineering-marvel-of-new-slim-hardware-innovation/" },
  { date: "2025-07-25", brand: "Samsung", label: "Z Fold7·Flip7", models: ["Z Fold7", "Z Flip7", "Z Flip7 FE"], url: "https://news.samsung.com/us/samsung-elevates-foldable-era-everyday-well-being-global-launch-galaxy-z-fold7-galaxy-z-flip7-galaxy-watch8-series/" },
  { date: "2025-09-19", brand: "Apple", label: "iPhone 17 시리즈", models: ["iPhone 17 Pro Max", "iPhone 17 Pro", "iPhone 17", "iPhone Air"], url: "https://www.apple.com/ca/newsroom/2025/09/get-ready-to-discover-the-next-generation-of-iphone-apple-watch-and-airpods/" },
  { date: "2026-01-07", brand: "Samsung", label: "A17", models: ["A17 5G", "A17"], url: "https://www.phonearena.com/news/galaxy-a17-5g-announcement_id176963" },
  { date: "2026-03-11", brand: "Samsung", label: "S26 시리즈", models: ["S26 Ultra", "S26+", "S26"], url: "https://news.samsung.com/us/samsung-unveils-galaxy-s26-series-most-intuitive-galaxy-ai-phone-yet/" },
  { date: "2026-03-11", brand: "Apple", label: "iPhone 17e", models: ["iPhone 17e"], url: "https://www.apple.com/newsroom/2026/03/apple-introduces-iphone-17e/" },
  { date: "2026-04-09", brand: "Samsung", label: "A57·A37", models: ["A57 5G", "A57", "A37 5G", "A37"], url: "https://news.samsung.com/us/samsung-unveils-galaxy-a57-5g-galaxy-a37-5g-pro-level-features-awesome-price/" },
  { date: "2026-07-14", brand: "Samsung", label: "A27", models: ["A27 5G", "A27"], url: "https://news.samsung.com/us/samsung-galaxy-a27-5g-immersive-display-awesome-intelligence-more-users/" },
  { date: "2026-08-07", brand: "Samsung", label: "Z Fold8·Flip8", models: ["Z Fold8 Ultra", "Z Fold8", "Z Flip8"], url: "https://news.samsung.com/us/samsung-launches-galaxy-z-fold8-ultra-fold8-flip8-watch-ultra2-watch9/" },
  { date: "2026-09-04", brand: "Samsung", label: "S26 FE", models: ["S26 FE"], url: "https://www.sammyfans.com/2026/08/27/samsung-galaxy-s26-fe-us-prices-and-release-date/" },
  { date: "2026-09-18", brand: "Apple", label: "iPhone 18 Pro", models: ["iPhone 18 Pro", "iPhone 18 Pro Max"], url: "https://www.apple.com/newsroom/2026/09/get-ready-to-experience-iphone-18-pro-the-new-apple-watch-lineup-and-airpods-5/" },
  { date: "2026-10-23", brand: "Apple", label: "iPhone Duo", models: ["iPhone Duo"], url: "https://www.apple.com/newsroom/2026/09/apple-unveils-iphone-duo/" },
];
export const launchOf = (model) => LAUNCHES.find((l) => l.models.includes(model))?.date ?? null;
