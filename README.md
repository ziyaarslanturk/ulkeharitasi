# Ülke Haritaları (Offline Maps for Trailo PRO)

Bu depo, Trailo PRO uygulaması için çevrimdışı kullanılabilen SQLite tabanlı (`.mbtiles` / WebP) OpenStreetMap harita paketlerinin katalog dosyasını ve bu paketleri oluşturmak için kullanılan üretim araçlarını barındırır. 

Harita verileri ve işlenmiş kareler (tiles) binary büyüklüklerinden dolayı Git deposuna doğrudan eklenmez; **GitHub Releases** altında yayımlanır.

## Yapı
- `maps.json`: Uygulamanın okuduğu harita paketleri kataloğudur.
- `tools/`: OSM .pbf dosyalarını indirmek, Docker ile kareleri oluşturmak ve .mbtiles olarak sıkıştırıp GitHub'a yüklemek için kullanılan Python ve Bash betiklerini içerir.
- `.github/workflows/`: `maps.json` şemasını ve dosya boyut sınırlarını (max 1.5 GB) otomatik olarak denetler.

## Kullanım (Trailo PRO Geliştiricisi İçin)
Harita üretimi için Docker kurulu ve yeterli disk alanı olan (100+ GB) bir bilgisayarda `tools` altındaki betikler çalıştırılır.
