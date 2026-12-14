<div align="center">

# md2pdf

*Clic derecho en un archivo Markdown en Nemo y tenés un PDF listo para leer o imprimir.*

![Python](https://img.shields.io/badge/python-uv-blue?style=flat-square)
![Plataforma](https://img.shields.io/badge/plataforma-Linux%20con%20Nemo-informational?style=flat-square)
![Paquete](https://img.shields.io/badge/paquete-.deb-orange?style=flat-square)

[Features](#features) • [Instalación](#instalación) • [Uso](#uso) • [Cómo funciona](#cómo-funciona)

</div>

md2pdf agrega un submenú **PDF** al menú contextual de Nemo para los archivos `.md` y `.markdown`. Elegís el formato y el PDF queda junto al original, con una notificación de escritorio al terminar.

Es para quien escribe notas, apuntes o documentación en Markdown y quiere pasarlos a papel o compartirlos.

## Features

- Tres formatos: simple, doble (dos columnas) y paginado (para imprimir), y una variante de simple y paginado para los doc de learn, con las citas numeradas.
- Salida en A4 con texto justificado y guionado, número de sección en el margen y fecha en la primera página.
- Los bloques de código llevan rótulo y resaltado en escala de grises. También admite tablas, diagramas SVG e imágenes (PNG, JPG, WebP), locales o de internet; las remotas se descargan al convertir.
- El `.deb` suma las acciones de Nemo y arma el submenú del usuario. Las librerías de Python las baja `uv` la primera vez.

| Opción | Archivo de salida | Formato |
|---|---|---|
| PDF simple | `nombre.pdf` | A4, una columna |
| PDF doble | `nombre-doble.pdf` | A4, dos columnas justificado |
| PDF paginado | `nombre-paginado.pdf` | Simple, con dos páginas por cara para imprimir doble faz |
| PDF learn | `nombre.pdf` y `nombre-fuentes.pdf` | Simple, para un doc de learn: cada cita es un número y la bibliografía va en un PDF aparte |
| PDF learn paginado | `nombre-paginado.pdf` y `nombre-fuentes-paginado.pdf` | Paginado, con las citas de learn |

## Instalación

Requisitos: Linux con Nemo, [uv](https://docs.astral.sh/uv/), `fakeroot` y `dpkg-deb` para construir el paquete. El paquete depende de `libnotify-bin` y `poppler-utils`.

```bash
./build-deb.sh
sudo apt install ./dist/md2pdf_0.1.0_all.deb
nemo -q
```

> [!NOTE]
> El submenú de Nemo se arma por usuario. El instalador lo hace para quien corrió `sudo`; para otros usuarios ejecutá `md2pdf-menu`. Sin eso, las opciones aparecen sueltas en el menú.

## Uso

Desde Nemo: clic derecho sobre un `.md`, **PDF** y elegir la opción.

Desde la terminal:

```bash
md2pdf simple archivo.md      # archivo.pdf
md2pdf doble archivo.md       # archivo-doble.pdf
md2pdf paginado archivo.md    # archivo-paginado.pdf
md2pdf learn doc.md           # doc.pdf y doc-fuentes.pdf
md2pdf learn-paginado doc.md  # doc-paginado.pdf y doc-fuentes-paginado.pdf
```

En los modos learn, un enlace a una fuente de la sección `## Fuentes` pasa a ser el número de esa fuente: arriba, a la mitad del tamaño del texto, y al 55% de opacidad. Una cita sin enlace con la forma `(Apellido, ...)` también pasa a ser el número, si el apellido es de una sola fuente. Si la cita va sola entre paréntesis, `([Autor](url))`, el número reemplaza al paréntesis; en medio de la prosa el texto del enlace queda y el número va detrás. La bibliografía sale del documento y va a su propio PDF, con las fuentes numeradas y cada enlace completo. Los enlaces que no están en `## Fuentes` no cambian.

El comando imprime la ruta de cada PDF generado. Con `MD2PDF_SILENCIO=1` no muestra la notificación de escritorio.

## Cómo funciona

![Diagrama de contexto](docs/images/contexto.svg)

Nemo ejecuta `md2pdf` con la opción elegida. El script lee el `.md`, genera el PDF con `src/md2pdf/pdf.py` (y `paginar.py` para el modo paginado) y lo escribe junto al original. La primera vez, `uv` instala las librerías de Python desde PyPI; al terminar se avisa con `notify-send`.

## Pruebas

```bash
tests/test.sh
```

Requiere `uv` y `poppler-utils`. El workflow de GitHub Actions corre las pruebas y arma el `.deb` en cada push.

## Actualizaciones con apt

Al instalar el `.deb` publicado, el paquete agrega el repositorio `https://ciromirkin.github.io/md2pdf` y su clave, así que `sudo apt update && sudo apt upgrade` trae las versiones nuevas.

Para actualizar solo este paquete: `sudo apt update && sudo apt install --only-upgrade md2pdf`. El `apt update` va primero porque `--only-upgrade` usa la lista de versiones que quedó de la última vez.

Para publicar una versión: `git tag v0.2.0 && git push --tags`. El workflow `release` arma el `.deb`, firma el repositorio y lo publica en GitHub Pages. Necesita los secretos `GPG_PRIVATE_KEY` y `GPG_KEY_ID` y Pages activado con origen "GitHub Actions".
