# CA adicionales para construir la imagen

Si la red sale por un proxy que inspecciona TLS, copia aquí su CA raíz (`.crt` o `.pem`, en PEM)
antes de construir: npm la usará para descargar los paquetes. Los ficheros de esta carpeta no se
suben al repositorio. Ver `docs/despliegue.md`, «Construir detrás de un proxy».
