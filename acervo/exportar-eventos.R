# Rscript exportar-eventos.R <CSV mensais> <public> <recorte.shp> <data final> [CSV diarios]
library(sf)
library(data.table)
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) >= 4)
src <- args[1]
out <- args[2]
dir.create(file.path(out,"evolucao"),recursive=TRUE,showWarnings=FALSE)
inicio <- as.Date("2026-08-01")
fim <- as.Date(args[4])
stopifnot(!is.na(fim),fim>=inicio)
dias <- seq(inicio, fim, by = "day")
fuso <- "America/Belem"
crs <- "+proj=laea +lat_0=-2.438 +lon_0=-54.708 +ellps=GRS80 +units=m +no_defs"
centro <- st_sfc(st_point(c(0, 0)), crs = crs)
halo <- st_buffer(centro,320000,nQuadSegs=180)
vazio <- st_sfc(st_multipolygon(), crs=crs)
recorte <- st_union(st_make_valid(st_transform(st_geometry(st_read(args[3],quiet=TRUE)),crs)))
arquivos <- sort(Sys.glob(file.path(src,"focos_mensal_br_*.csv")))
if(length(args)>=5) arquivos <- c(arquivos,sort(Sys.glob(file.path(args[5],"focos_diario_br_*.csv"))))
stopifnot(length(arquivos)>0)
sensores <- c("AQUA_M-T", "TERRA_M-M", "NPP-375", "NOAA-20", "NOAA-21")
focos <- rbindlist(lapply(arquivos, function(f) {
  cab <- names(fread(f,nrows=0))
  x <- fread(f,select=intersect(cab,c("id","lat","lon","data_hora_gmt","data","satelite")),showProgress=FALSE)
  if(!"data_hora_gmt"%in%names(x)) setnames(x,"data","data_hora_gmt")
  if(!"id"%in%names(x)) x[,id:=paste(data_hora_gmt,satelite,lat,lon)]
  x[satelite %in% sensores & between(lat, -5.4, .6) & between(lon, -57.8, -51.6),.(id=as.character(id),lat,lon,data_hora_gmt,satelite)]
}))
focos <- unique(focos, by = c("lat","lon","data_hora_gmt","satelite"))
focos[, instante := as.POSIXct(data_hora_gmt, tz = "UTC")]
focos[, dia := as.Date(instante, tz = fuso)]
focos <- focos[dia %between% c(inicio, fim)]
stopifnot(nrow(focos)>0L,!anyNA(focos$instante))
setorder(focos, instante, id)
pts <- st_transform(st_as_sf(focos, coords = c("lon", "lat"), crs = 4326), crs)
idx <- sort(st_intersects(halo, pts)[[1]])
pts <- st_geometry(pts)[idx]
focos <- focos[idx]
print(focos[, .N, by = satelite])

# Os círculos se conectam por proximidade espacial e temporal segundo a adaptação local.
xy <- st_coordinates(pts)
buffers <- st_buffer(pts, 400, nQuadSegs = 12)
script_arg <- sub("^--file=", "", grep("^--file=", commandArgs(), value = TRUE))
cpp <- file.path(dirname(normalizePath(script_arg)), "agrupamento.cpp")
Rcpp::sourceCpp(cpp)
gb <- geos::as_geos_geometry(buffers)
message("Reconstruindo os eventos...")
grafo <- reconstruir_grafo(xy, as.numeric(focos$instante), as.numeric(focos$dia),
                           function(i) geos::geos_area(geos::geos_unary_union(geos::geos_make_collection(gb[i]))) >= 1e6)
focos[, `:=`(dia_visivel = as.Date(grafo$dia_visivel, origin = "1970-01-01"),
             evento = grafo$evento)]
ok <- which(focos$evento > 0L)
stopifnot(all(focos$dia_visivel[ok] >= focos$dia[ok]))
message("Grafo concluído. Classificando a presença territorial...")
positivo <- function(z, g) {
  z <- geos::as_geos_geometry(z)
  cand <- which(geos::geos_prepared_intersects(z, g))
  if (!length(cand)) return(integer())
  dentro <- geos::geos_prepared_contains(z, g[cand])
  borda <- which(!dentro)
  if (length(borda)) dentro[borda] <- geos::geos_area(geos::geos_intersection(z, g[cand[borda]])) > 0
  cand[dentro]
}
loc <- ok[positivo(recorte, gb[ok])]
stopifnot(length(loc) > 0)
message(length(loc), " buffers com área no recorte")
stopifnot(length(args)>=6)
limites <- st_read(args[6],quiet=TRUE)
limites <- st_geometry(st_make_valid(st_transform(limites[match(paste0("zona",0:3),limites$tipo),],crs)))
protegidas <- lapply(2:4,function(k) geos::as_geos_geometry(limites[k]))
# Prioridade para a intersecao e complemento exato no recorte.
zonas <- rev(protegidas)
resto <- geos::as_geos_geometry(recorte)
for(k in seq_along(zonas)) {
  zonas[[k]] <- geos::geos_intersection(resto,zonas[[k]])
  resto <- geos::geos_difference(resto,zonas[[k]])
}
zonas <- c(list(resto),rev(zonas))
cortar <- function(g,z) {
  j <- which(geos::geos_prepared_intersects(z,g))
  if(!length(j)) return(list(i=integer(),g=g[j]))
  p <- g[j]
  # Preserve geometries already entirely in the zone and overlay only the edge.
  borda <- which(!geos::geos_prepared_contains(z,p))
  if(length(borda)) p[borda] <- geos::geos_intersection(z,p[borda])
  ok <- which(geos::geos_area(p)>1e-4)
  list(i=j[ok],g=p[ok])
}
g_recorte <- geos::as_geos_geometry(recorte)
poligonos <- function(g) {
  p <- suppressWarnings(st_collection_extract(st_as_sfc(g, crs=crs), "POLYGON"))
  p <- suppressWarnings(st_cast(p, "MULTIPOLYGON"))
  lapply(st_transform(p,4326),unclass)
}
grav <- function(x,arq) jsonlite::write_json(x,file.path(out,arq),auto_unbox=TRUE,digits=7)
vis <- focos$dia_visivel
acum <- geos::as_geos_geometry(vazio)
ids <- integer()
stats <- vector("list",length(dias))
ids_classe <- rep(list(integer()),4)
area_classe <- numeric(4)
dir.create(file.path(out,"perimetros"),showWarnings=FALSE)
for(i in seq_along(dias)) {
  j <- loc[which(vis[loc]==dias[i])]
  k <- sort(unique(focos$evento[j]))
  novos <- list()
  grupos <- list()
  novos_classe <- rep(list(list()),4)
  if(length(j)) {
    o <- order(focos$evento[j])
    geom <- geos::geos_unary_union(geos::geos_make_collection(gb[j[o]], feature_id=match(focos$evento[j[o]],k)))
    geom <- geos::geos_intersection(g_recorte,geom)
    hoje <- geos::geos_unary_union(geos::geos_make_collection(geom))
    incremento <- geos::geos_difference(hoje,acum)
    novos <- poligonos(incremento)
    for(c in seq_along(zonas)) {
      z <- zonas[[c]]
      f <- cortar(geom,z)
      ids_classe[[c]] <- union(ids_classe[[c]],k[f$i])
      grupos <- c(grupos,Map(function(id,g) list(id=id,c=c-1L,p=poligonos(g)),k[f$i],
        lapply(seq_along(f$g),function(a) f$g[a])))
      inc <- cortar(incremento,z)$g
      if(length(inc)) {
        novos_classe[[c]] <- poligonos(inc)
        area_classe[c] <- area_classe[c]+sum(geos::geos_area(inc))/1e6
      }
    }
    acum <- geos::geos_union(acum,hoje)
    ids <- union(ids,k)
  }
  grav(list(eventos=grupos,novo=novos_classe),sprintf("evolucao/%s.json",dias[i]))
  grav(novos,sprintf("perimetros/%s.json",dias[i]))
  stats[[i]] <- list(dia=as.character(dias[i]),eventos=length(ids),area=geos::geos_area(acum)/1e6,eventosClasse=lengths(ids_classe),areaClasse=area_classe)
  if(i%%10==0) message("Exportado dia ",i)
}
grav(stats,"eventos-diarios.json")
