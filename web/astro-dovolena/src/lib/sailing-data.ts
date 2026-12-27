import fs from 'node:fs';
import path from 'node:path';

export interface VoyageVideo {
  youtubeId: string;
  title: string;
  badge: string;
}

export interface SailingPageMeta {
  id: number;
  slug: string;
  path: string;
  title: string;
  heading: string;
  description: string;
  breadcrumbName: string;
  osmUrl: string;
  isNewVoyage?: boolean;
  cardTitle?: string;
  cardYear?: string;
  cardSummary?: string;
  cardTheme?: string;
  cardTag?: string;
  videos?: VoyageVideo[];
}

export const SAILING_PAGES: SailingPageMeta[] = [
  {
    id: 126,
    slug: 'index',
    path: '/',
    title: 'Dovolená na lodi · Plavby, mapy a lodní deníky | Jachty a plachty',
    heading: 'Vítr do plachet. Zážitky do života.',
    description:
      'Společné námořní plavby na plachetnicích a katamaránech (2019–2026). Přehled vyplutí, hloubkové námořní mapy, plachetnicový plánovač tras, živé lodní deníky, videa z paluby a kontakty na posádku.',
    breadcrumbName: 'Dovolená na lodi',
    osmUrl: 'https://map.openseamap.org/?zoom=6&lat=38.50&lon=18.00',
  },
  {
    id: 880,
    slug: 'mapa',
    path: '/mapa/',
    title: 'Mapy plaveb a záznamy tras | Jachty a plachty',
    heading: 'Mapy plaveb a záznamy tras',
    description:
      'Hloubkové námořní mapy (OpenWaters Seamap, EMODnet Bathymetry, OpenSeaMap), plachetnicový plánovač tras s ORC polárami, záznam polohy Garmin InReach a živý lodní deník.',
    breadcrumbName: 'Mapy plaveb',
    osmUrl: 'https://map.openseamap.org/?zoom=6&lat=38.50&lon=18.00',
  },
  {
    id: 868,
    slug: 'kalendar-kontakty',
    path: '/kalendar-kontakty/',
    title: 'Kalendář plaveb a kontakty na posádku | Jachty a plachty',
    heading: 'Kalendář a kontakty',
    description:
      'Termíny plánovaných i uskutečněných plaveb v Google Kalendáři a spojení na naši jachtařskou partu (Facebook, WhatsApp, Discord).',
    breadcrumbName: 'Kalendář a kontakty',
    osmUrl: 'https://map.openseamap.org/?zoom=6&lat=38.50&lon=18.00',
  },
  {
    id: 1303,
    slug: 'recko-lefkada-2026',
    path: '/recko-lefkada-2026/',
    title: 'Řecko · Lefkada 2026 – lodní deník, mapa a videa | Jachty a plachty',
    heading: 'Řecko · Lefkada 2026',
    description:
      'Flotilová plavba Jónským mořem (lodě Amore a Sophia, červenec–srpen 2026). Interaktivní mapa OpenSeaMap, denní přehled zápisů, itinerář a 2 filmy z plavby.',
    breadcrumbName: 'Řecko · Lefkada 2026',
    osmUrl: 'https://map.openseamap.org/?zoom=9&lat=38.62&lon=20.65',
    isNewVoyage: false,
    cardTitle: 'Řecko · Lefkada',
    cardYear: '2026',
    cardSummary: 'Jónské ostrovy, dvě lodě (Amore a Sophia), interaktivní mapa a 2 filmy z plavby.',
    cardTheme: 'lefkada',
    cardTag: 'LODNÍ DENÍK · 2 VIDEA',
    videos: [
      { youtubeId: 'tGLDqUt25FY', title: 'Plavba Řeckem · červenec 2026', badge: 'Film z plavby' },
      { youtubeId: 'wOWOjfAqB_4', title: 'Potápění v Řecku · červenec 2026', badge: 'Pod hladinou' },
    ],
  },
  {
    id: 1528,
    slug: 'karibik-2025',
    path: '/karibik-2025/',
    title: 'Karibik 2025 – letní plavba a video z paluby | Jachty a plachty',
    heading: 'Karibik 2025',
    description:
      'Letní plavba Karibským mořem mezi Návětrnými ostrovy v červenci 2025. Přehled oblasti, námořní mapa OpenSeaMap a celovečerní film z plavby.',
    breadcrumbName: 'Karibik 2025',
    osmUrl: 'https://map.openseamap.org/?zoom=8&lat=13.55&lon=-61.10',
    isNewVoyage: true,
    cardTitle: 'Karibik',
    cardYear: '2025',
    cardSummary: 'Letní plavba Karibským mořem mezi Návětrnými ostrovy a celovečerní film z paluby.',
    cardTheme: 'karibik',
    cardTag: 'VIDEO Z PLAVBY',
    videos: [{ youtubeId: 'mEBz3Wr4Eeg', title: 'Karibik · červenec 2025', badge: 'Film z plavby' }],
  },
  {
    id: 1530,
    slug: 'recko-2024',
    path: '/recko-2024/',
    title: 'Řecko 2024 – podzimní plavba a video z cesty | Jachty a plachty',
    heading: 'Řecko 2024',
    description:
      'Podzimní plavba řeckými ostrovy v říjnu 2024. Informace o oblasti plavby, odkazy na námořní mapu a filmový záznam na kanálu Jachty a plachty.',
    breadcrumbName: 'Řecko 2024',
    osmUrl: 'https://map.openseamap.org/?zoom=8&lat=37.65&lon=23.70',
    isNewVoyage: true,
    cardTitle: 'Řecko',
    cardYear: '2024',
    cardSummary: 'Podzimní plavba řeckými ostrovy a zátokami se záznamem cesty na YouTube.',
    cardTheme: 'lefkada',
    cardTag: 'VIDEO Z PLAVBY',
    videos: [{ youtubeId: 'Uk5S0N5lx84', title: 'Řecko · říjen 2024', badge: 'Film z plavby' }],
  },
  {
    id: 1532,
    slug: 'kanarske-ostrovy-2024',
    path: '/kanarske-ostrovy-2024/',
    title: 'Kanárské ostrovy 2024 – atlantická plavba a film | Jachty a plachty',
    heading: 'Kanárské ostrovy 2024',
    description:
      'Atlantická plavba mezi Kanárskými ostrovy v červenci 2024. Pasátový jachtink, námořní mapa oblasti a video z výpravy.',
    breadcrumbName: 'Kanárské ostrovy 2024',
    osmUrl: 'https://map.openseamap.org/?zoom=8&lat=28.15&lon=-16.40',
    isNewVoyage: true,
    cardTitle: 'Kanárské ostrovy',
    cardYear: '2024',
    cardSummary: 'Atlantická přeplavba v pasátovém větru mezi Kanárskými ostrovy a film z výpravy.',
    cardTheme: 'atlantik',
    cardTag: 'VIDEO Z PLAVBY',
    videos: [{ youtubeId: 'MxllmguM7l4', title: 'Kanárské ostrovy · červenec 2024', badge: 'Film z plavby' }],
  },
  {
    id: 1534,
    slug: 'kapverdy-2024',
    path: '/kapverdy-2024/',
    title: 'Kapverdy 2024 – oceánská plavba a video z paluby | Jachty a plachty',
    heading: 'Kapverdy 2024',
    description:
      'Zimní oceánská plavba souostrovím Kapverd v únoru 2024. Přehled plavby v Atlantiku, mapa oblasti a film z cesty na YouTube.',
    breadcrumbName: 'Kapverdy 2024',
    osmUrl: 'https://map.openseamap.org/?zoom=8&lat=16.60&lon=-24.30',
    isNewVoyage: true,
    cardTitle: 'Kapverdy',
    cardYear: '2024',
    cardSummary: 'Zimní oceánská plavba souostrovím Kapverd v Atlantiku a video z paluby.',
    cardTheme: 'kapverdy',
    cardTag: 'VIDEO Z PLAVBY',
    videos: [{ youtubeId: '4mAVmQZfqA0', title: 'Kapverdské ostrovy · únor 2024', badge: 'Film z plavby' }],
  },
  {
    id: 1536,
    slug: 'thajsko-2023',
    path: '/thajsko-2023/',
    title: 'Thajsko 2023 – plavba Andamanským mořem a video | Jachty a plachty',
    heading: 'Thajsko 2023',
    description:
      'Exotická plavba Andamanským mořem mezi ostrovy jižního Thajska v červenci 2023. Přehled oblasti, námořní mapa a film z výpravy.',
    breadcrumbName: 'Thajsko 2023',
    osmUrl: 'https://map.openseamap.org/?zoom=9&lat=7.95&lon=98.60',
    isNewVoyage: true,
    cardTitle: 'Thajsko',
    cardYear: '2023',
    cardSummary: 'Exotická plavba Andamanským mořem mezi vápencovými ostrovy jižního Thajska.',
    cardTheme: 'thajsko',
    cardTag: 'VIDEO Z PLAVBY',
    videos: [{ youtubeId: 'z0jidEAg_6A', title: 'Thajsko · červenec 2023', badge: 'Film z plavby' }],
  },
  {
    id: 1103,
    slug: 'chorvatsko-2023',
    path: '/chorvatsko-2023/',
    title: 'Chorvatsko 2023 – velikonoční plavba Jadranem | Jachty a plachty',
    heading: 'Chorvatsko 2023',
    description:
      'Velikonoční plavba na třech plachetnicích z Biogradu na Moru (duben 2023). Archiv přípravy cesty, posádky, námořní mapa Jadranu a Beaufortova stupnice.',
    breadcrumbName: 'Chorvatsko 2023',
    osmUrl: 'https://map.openseamap.org/?zoom=10&lat=43.94&lon=15.45',
    isNewVoyage: false,
    cardTitle: 'Chorvatsko',
    cardYear: '2023',
    cardSummary: 'Velikonoční plavba na třech plachetnicích z Biogradu na Moru po ostrovech Jadranu.',
    cardTheme: 'chorvatsko',
    cardTag: 'PLÁNY A ZÁPISKY',
    videos: [],
  },
  {
    id: 598,
    slug: 'karibik-2022',
    path: '/karibik-2022/',
    title: 'Karibik 2022 – plavba z Martiniku a film z cesty | Jachty a plachty',
    heading: 'Karibik 2022',
    description:
      'Karibská plavba na katamaránu a plachetnici z ostrova Martinik (červen 2022). Archiv přípravy, námořní mapa oblasti a film z plavby.',
    breadcrumbName: 'Karibik 2022',
    osmUrl: 'https://map.openseamap.org/?zoom=8&lat=13.55&lon=-61.14',
    isNewVoyage: false,
    cardTitle: 'Karibik',
    cardYear: '2022',
    cardSummary: 'Karibská výprava z ostrova Martinik na katamaránu a plachetnici včetně filmu z cesty.',
    cardTheme: 'karibik',
    cardTag: 'VIDEO · ZÁPISKY',
    videos: [{ youtubeId: 'Ilo9cgPBweI', title: 'Karibik · červen 2022', badge: 'Film z plavby' }],
  },
  {
    id: 621,
    slug: 'chorvatsko-2021',
    path: '/chorvatsko-2021/',
    title: 'Chorvatsko 2021 – flotilová plavba šesti lodí | Jachty a plachty',
    heading: 'Chorvatsko 2021',
    description:
      'Flotilová plavba šesti plachetnic z přístavu Kaštela (září 2021, 196 NM). Archiv přípravy, přehled lodí, mapa středního Jadranu a film z plavby.',
    breadcrumbName: 'Chorvatsko 2021',
    osmUrl: 'https://map.openseamap.org/?zoom=10&lat=43.50&lon=16.26',
    isNewVoyage: false,
    cardTitle: 'Chorvatsko',
    cardYear: '2021',
    cardSummary: 'Podzimní flotilová plavba šesti plachetnic z přístavu Kaštela (196 NM) a film z plavby.',
    cardTheme: 'chorvatsko',
    cardTag: 'VIDEO · ZÁPISKY',
    videos: [{ youtubeId: 'RI-tfUtB4pM', title: 'Chorvatsko · září 2021', badge: 'Film z plavby' }],
  },
  {
    id: 739,
    slug: 'italie-2021',
    path: '/italie-2021/',
    title: 'Itálie · Liparské ostrovy 2021 – plavba a videa | Jachty a plachty',
    heading: 'Itálie · Liparské ostrovy 2021',
    description:
      'Letní plavba ze Sicílie (Portorosa) kolem Liparských ostrovů a sopky Stromboli (červenec 2021, 175 NM). Archiv trasy, mapa a videa z plavby.',
    breadcrumbName: 'Itálie 2021',
    osmUrl: 'https://map.openseamap.org/?zoom=9&lat=38.50&lon=14.85',
    isNewVoyage: false,
    cardTitle: 'Itálie · Lipary',
    cardYear: '2021',
    cardSummary: 'Letní plavba ze Sicílie kolem Liparských ostrovů a sopky Stromboli (175 NM).',
    cardTheme: 'italie',
    cardTag: 'VIDEO · ZÁPISKY',
    videos: [{ youtubeId: 'V0k1kNLKcdE', title: 'Liparské ostrovy · červenec 2021', badge: 'Film z plavby' }],
  },
  {
    id: 387,
    slug: 'recko-2020',
    path: '/recko-2020/',
    title: 'Řecko 2020 – plavba z Athén a film z cesty | Jachty a plachty',
    heading: 'Řecko 2020',
    description:
      'Letní plavba na dvou plachetnicích z Athén (srpen 2020, 172 NM). Archiv přípravy cesty, námořní mapa Saronského zálivu a videa z paluby.',
    breadcrumbName: 'Řecko 2020',
    osmUrl: 'https://map.openseamap.org/?zoom=9&lat=37.70&lon=23.50',
    isNewVoyage: false,
    cardTitle: 'Řecko',
    cardYear: '2020',
    cardSummary: 'Letní plavba na dvou plachetnicích z Athén Saronským zálivem (172 NM) a film z cesty.',
    cardTheme: 'lefkada',
    cardTag: 'VIDEO · ZÁPISKY',
    videos: [{ youtubeId: 'Bo_wMcyf8VA', title: 'Řecko · srpen 2020', badge: 'Film z plavby' }],
  },
  {
    id: 1539,
    slug: 'chorvatsko-sibenik-vodice-2019',
    path: '/chorvatsko-sibenik-vodice-2019/',
    title: 'Chorvatsko · Šibenik & Vodice 2019 – kvalifikační plavba (Kurz C) | Jachty a plachty',
    heading: 'Chorvatsko · Šibenik & Vodice 2019',
    description:
      'Kvalifikační praktická plavba pro průkaz C (14.–20. září 2019, loď Golf 2 · Sun Odyssey 45.2, 136 NM) v šibenickém souostroví a k ostrovu Veliki Drvenik.',
    breadcrumbName: 'Chorvatsko · Šibenik 2019',
    osmUrl: 'https://map.openseamap.org/?zoom=10&lat=43.70&lon=15.75',
    isNewVoyage: true,
    cardTitle: 'Chorvatsko · Šibenik',
    cardYear: '2019',
    cardSummary: 'Kvalifikační plavba pro průkaz C na lodi Golf 2 (136 NM) kolem ostrovů Kakan, Žirje, Prvić a Veliki Drvenik.',
    cardTheme: 'chorvatsko',
    cardTag: 'KURZ C · LODNÍ DENÍK',
    videos: [],
  },
  {
    id: 1538,
    slug: 'holandsko-2019',
    path: '/holandsko-2019/',
    title: 'Holandsko 2019 – plavba Frískem a IJsselmeer | Jachty a plachty',
    heading: 'Holandsko 2019',
    description:
      'Letní plavba holandskými kanály, jezery a mořem IJsselmeer v červenci 2019. Přehled oblasti, námořní mapa a film z plavby.',
    breadcrumbName: 'Holandsko 2019',
    osmUrl: 'https://map.openseamap.org/?zoom=9&lat=52.85&lon=5.40',
    isNewVoyage: true,
    cardTitle: 'Holandsko',
    cardYear: '2019',
    cardSummary: 'Plavba holandskými kanály, jezery a mořem IJsselmeer se zdvihacími mosty.',
    cardTheme: 'holandsko',
    cardTag: 'VIDEO Z PLAVBY',
    videos: [{ youtubeId: 'hT1H3qS4wPE', title: 'Holandsko · červenec 2019', badge: 'Film z plavby' }],
  },
];

export const VOYAGE_PAGES = SAILING_PAGES.filter((p) => p.cardTitle);

export function loadVoyageHtml(slug: string): string {
  const filePath = path.resolve(process.cwd(), 'src/data/voyages', `${slug}.html`);
  if (!fs.existsSync(filePath)) return '';
  return fs.readFileSync(filePath, 'utf8');
}

export function loadSophiaLogbookHtml(): string {
  const filePath = path.resolve(process.cwd(), 'src/data/voyages/sophia-logbook.html');
  if (!fs.existsSync(filePath)) return '';
  return fs.readFileSync(filePath, 'utf8');
}
