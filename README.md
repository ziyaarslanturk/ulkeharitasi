# ulkeharitasi: çevrimdışı harita botu

GitHub Actions üzerinde çalışır; OSM verisini (Geofabrik) OpenMapTiles şemasında `.mbtiles` paketlerine çevirir,
**GitHub Releases**'e yükler ve uygulamanın okuduğu `maps.json` kataloğunu üretir. Uygulamaya dokunmaz.

## Kurulum (bir kez)
1. Bu klasörün tamamını `ziyaarslanturk/ulkeharitasi` deposuna yükle (public olmalı: Actions dakikası sınırsız).
2. Settings → Actions → General → **Workflow permissions: Read and write**.
3. Actions → **Harita botu** → Run workflow (`mode=plan` önce bölünmeyi gösterir, `mode=run` üretir).
4. Sonrası otomatik: 6 saatte bir çalışır, kaldığı yerden devam eder, bitince baştan (TR) başlayıp yalnızca değişenleri günceller.

## Nasıl çalışır
| Konu | Davranış |
|---|---|
| Sıra | `config.yaml > countries` sırası, TR ilk |
| Bölme | TR: 81 il (`data/regions.json` kutuları). DE/US/RU: kaynak büyükse Geofabrik eyalet/bölge dosyaları. Diğerleri: tahmini çıktı > `part_target_mb` ise alt bölge, yoksa ızgara |
| Zoom | z0–14; parça sınıra sığmazsa o parça için z13, z12'ye düşer |
| Boyut | dosya ≤ 1500 MB (GitHub sınırı 2 GiB), toplam bütçe `max_total_gb` |
| Hız | tek bağlantı, 24 Mbit/sn, dosyalar arası 20 sn, günlük 60 GB tavan, 429/503'te Retry-After'a uyar |
| Kaynak | Geofabrik; hata verirse `mirrors` sırayla denenir (aynı hız sınırıyla) |
| Güncelleme | 7 günde bir md5 kontrolü (küçük istek); değişmişse ve paket ≥45 günlükse yeniden üretilir |
| Depo boyutu | İkili dosya depoya girmez. Yeni paket yüklenir, katalog güncellenir, eski paket 1 saat sonra silinir |
| Hata | Bir parça/ülke düşerse diğerleri sürer; 1s→6s→24s→72s bekleyip yeniden dener |

Durum: `bot-state` sürümündeki `state.json`. Özet: her çalışmanın Summary sayfası. `python -m tools.mapbot status`.

## maps.json
Uygulamanın `MapPackCatalog.parse` biçimi (`id,name,minzoom,maxzoom,size,sha256,url,version,license`) + `country`, `bbox`.
Paket adı `{id}-{sürüm}.mbtiles` (URL sürümlüdür; uygulama yerel dosyayı `{id}.mbtiles` olarak kaydeder).

## Yerel deneme
`pip install -r requirements.txt && python -m pytest tests` · `python -m tools.mapbot plan --only TR,DE`
