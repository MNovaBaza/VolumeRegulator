# VolumeRegulator
My nephews were being a little too noisy while playing on the pc. A Fix for this that alerts them, and lock the computer if they persist.

# VolumeRegulator

Utilidad ligera en Python para monitorear el nivel del micrófono en tiempo real y avisar cuando hablas demasiado fuerte, diseñada para no interrumpir juegos ni otras aplicaciones.

## Características

- **Calibración en vivo al iniciar:** Medidor en dBFS para ajustar los umbrales según la ganancia de tu micrófono.
- **Dos niveles de alerta:** Umbral amarillo (advertencia) y umbral rojo (crítico).
- **Overlay sin robo de foco:** Borde pulsante y aviso superior transparente que ignora clics y no minimiza programas.
- **Alerta sonora sincronizada:** Tonos suaves generados en memoria, sincronizados con el pulso visual (opcional).
- **Bloqueo automático opcional:** Bloquea la sesión de Windows si el nivel crítico persiste durante el tiempo configurado.
- **Control en bandeja del sistema:** Ícono en el *System Tray* para pausar, reconfigurar o cerrar la app.

## Requisitos

- **Sistema operativo:** Windows (usa `winsound` y `LockWorkStation` de la API de Windows).
- **Python:** 3.10 o superior.

## Instalación y uso

1. Clona el repositorio y entra a la carpeta:
   ```bash
   git clone <url-de-tu-repo>
   cd VolumeRegulator