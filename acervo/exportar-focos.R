library(sf)
library(data.table)
a <- commandArgs(TRUE)
dir.create(file.path(a[2],"focos"),recursive=TRUE,showWarnings=FALSE)
ao <- st_make_valid(st_transform(st_geometry(st_read(a[3],quiet=TRUE)),4326))
g <- geos::as_geos_geometry(st_set_crs(ao,NA))
bb <- st_bbox(ao)
arquivos <- sort(Sys.glob(file.path(a[1],"focos_mensal_br_*.csv")))
if(length(a)>=5) arquivos <- c(arquivos,sort(Sys.glob(file.path(a[5],"focos_diario_br_*.csv"))))
todos <- rbindlist(lapply(arquivos,function(f) {
  cab <- names(fread(f,nrows=0))
  x <- fread(f,select=intersect(cab,c("lat","lon","data_hora_gmt","data","satelite")),showProgress=FALSE)
  if(!"data_hora_gmt"%in%names(x)) setnames(x,"data","data_hora_gmt")
  x <- x[between(lon,bb$xmin,bb$xmax)&between(lat,bb$ymin,bb$ymax)]
  x[geos::geos_prepared_intersects(g,geos::geos_make_point(x$lon,x$lat))]
}))
todos[,t:=as.numeric(as.POSIXct(data_hora_gmt,tz="UTC"))]
todos[,dia:=format(as.POSIXct(t,origin="1970-01-01"),tz="America/Belem",format="%Y-%m-%d")]
todos[,':='(lat=round(lat,5),lon=round(lon,5))]
todos <- unique(todos[!is.na(dia)&dia>="2026-08-01"],by=c("t","lat","lon","satelite"))
stopifnot(length(a)>=6)
z <- st_read(a[6],quiet=TRUE)
z <- st_geometry(st_make_valid(st_transform(z[match(paste0("zona",1:3),z$tipo),],4326)))
g <- geos::as_geos_geometry(st_set_crs(z,NA))
p <- geos::geos_make_point(todos$lon,todos$lat)
todos[,classe:=0L]
for(i in 1:3) todos[which(geos::geos_prepared_intersects(g[i],p)),classe:=i]
fim <- if(length(a)>=4)as.Date(a[4]) else as.Date(max(todos$dia))
dias <- seq(as.Date("2026-08-01"),fim,by="day")
contagens <- setNames(lapply(as.character(dias),function(d) todos[dia==d,.N]),as.character(dias))
jsonlite::write_json(contagens,file.path(a[2],"focos-contagens.json"),auto_unbox=TRUE)
classes <- setNames(lapply(as.character(dias),function(d) tabulate(todos[dia==d,classe]+1L,nbins=4L)),as.character(dias))
jsonlite::write_json(classes,file.path(a[2],"focos-classes.json"),auto_unbox=TRUE)
for(d in as.character(dias)){
  x <- todos[dia==d]
  linhas <- Map(function(t,y,x,s,c) list(t,y,x,s,c),x$t,x$lat,x$lon,x$satelite,x$classe)
  jsonlite::write_json(linhas,file.path(a[2],"focos",paste0(d,".json")),auto_unbox=TRUE,digits=8)
}
jsonlite::write_json(as.character(dias),file.path(a[2],"focos-dias.json"))
print(todos[,.N])



