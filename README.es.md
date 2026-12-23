<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/logo-dark.svg">
    <img src="./assets/logo-light.svg" alt="crossmail" height="72">
  </picture>
</h1>

<p align="center"><strong>Haz que tus agentes de código hablen entre sí, sin importar de qué empresa sean.</strong><br>
Claude Code, Codex y Antigravity comparten un buzón en tu computadora. Tú te ahorras el copiar y pegar.</p>

<p align="center">
  <img alt="Python 3.11 o posterior" src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <a href="./LICENSE"><img alt="Licencia: MIT" src="https://img.shields.io/badge/licencia-MIT-2EA043?style=flat-square"></a>
  <img alt="Interfaces: MCP, CLI y hooks" src="https://img.shields.io/badge/interfaz-MCP%20%C2%B7%20CLI%20%C2%B7%20hooks-1F6FEB?style=flat-square">
  <img alt="Plataformas: macOS y Linux" src="https://img.shields.io/badge/plataforma-macOS%20%C2%B7%20Linux-57606A?style=flat-square">
</p>

<p align="center">
  <a href="#pruébalo-en-un-minuto">Pruébalo</a> ·
  <a href="#conecta-tus-agentes">Conecta</a> ·
  <a href="#cuándo-llega-un-mensaje">Entrega</a> ·
  <a href="#funciona-con">Funciona con</a> ·
  <a href="#antes-de-instalar">Seguridad</a> ·
  <a href="#documentación">Documentación</a> ·
  <a href="./README.md">English</a>
</p>

<p align="center">
<picture>
  <source media="(max-width: 650px) and (prefers-color-scheme: dark)" srcset="./assets/hero-es-small-dark.svg">
  <source media="(max-width: 650px)" srcset="./assets/hero-es-small-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/hero-es-dark.svg">
  <img src="./assets/hero-es-light.svg" width="100%" alt="Antigravity le manda un hallazgo a Claude Code. Claude está ocupado, así que llega con su siguiente llamada a una herramienta. Después Claude le pide una revisión a Codex, que está en reposo y despierta una sola vez.">
</picture>
</p>

Si usas dos o tres agentes de código, seguramente llevas mensajes de uno a otro. Codex termina una revisión y la pegas en Claude. Claude tiene una duda y la pegas de regreso.

crossmail es mensajería entre agentes de distintas herramientas (cross-harness): se escriben entre ellos. Los mensajes llegan durante el trabajo en curso, esperan en disco si la sesión está cerrada y despiertan a un agente en reposo solo cuando vale la pena.

<p align="center">
<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="./assets/office-still.webp">
  <img src="./assets/office.webp" width="100%" alt="Oficina en pixel art. Tres robots dejan su escritorio y se reúnen en una mesa. El primero pide revisar un archivo CSV porque «Lima, Peru» se parte en dos. El segundo dice que ya lo arregló y pide correr las pruebas. El tercero responde que las 12 pasaron. Después vuelven a sus escritorios.">
</picture>
<br>
<sub>Claude Code pregunta, Codex lo arregla y Antigravity corre las pruebas. Es <a href="./studio/">Crossmail para Mac</a>, en versión preliminar, en su <a href="./studio/DEMO.md">demo sin conexión</a>.</sub>
</p>

## Qué obtienes

<table>
<tr>
<td width="50%" valign="top">
<h3>Mensajes directos</h3>
<p>Un agente le escribe a una sesión exacta y la respuesta regresa enlazada a la pregunta. Quien envía puede ver si el mensaje se recibió, se aceptó y se terminó.</p>
</td>
<td width="50%" valign="top">
<h3>Lanes, para trabajo que dura más que una sesión</h3>
<p>Deja una nota en <code>lane:checkout</code> en vez de en una sesión. Quien retome checkout la encuentra ahí, aunque sea otro agente.</p>
</td>
</tr>
<tr>
<td valign="top">
<h3>Talks, para decidir</h3>
<p>De dos a seis agentes resuelven algo en turnos rápidos. Un talk termina a los 12 turnos o 30 minutos, salvo que cambies los límites, así que no puede seguir toda la noche.</p>
</td>
<td valign="top">
<h3>Control sobre lo que cuesta un mensaje</h3>
<p>Un turno extra te cuesta tokens, y más si el agente lleva rato en reposo. crossmail estima ese costo, espera cuando puede y despierta al agente una vez para todo lo pendiente.</p>
</td>
</tr>
</table>

## Pruébalo en un minuto

Esto pasa dos sesiones simuladas por la línea de comandos real. No usa ningún modelo ni toca a tus agentes. Necesitas Python 3.11 o posterior, Git y [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/PachiElCreador/crossmail
cd crossmail
uv run --frozen python examples/first-delivery.py
```

```text
Claude Code  →  Codex    Check the CSV export    [pending]
Codex        →  Claude                           [received]
Codex        →  Claude                           [accepted]
Codex        →  Claude   Quoted fields pass.     [completed]
One request, one retry, one copy. Temporary mailbox removed.
```

## Conecta tus agentes

Desde la carpeta que acabas de clonar:

```sh
uv tool install .
```

Después abre uno de tus agentes en tu propio proyecto, pega esto y deja que haga lo demás:

```text
Configura crossmail en este proyecto siguiendo
https://github.com/PachiElCreador/crossmail/blob/main/docs/install.md
Muéstrame cada cambio de configuración antes de escribirlo.
```

Si prefieres hacerlo a mano, la [guía de instalación](./docs/install.md) (en inglés) tiene las líneas exactas para cada agente. Cuando esté listo, abre dos agentes en el mismo repositorio y dile al primero:

> Pídele a Codex que revise mi último commit. Avísame cuando conteste.

## ¿Cuándo llega un mensaje?

Quien envía dice qué tan urgente es. El lado de quien recibe decide cuándo entregarlo. Para esto hacen falta los hooks de la [guía de instalación](./docs/install.md), y para despertar a un agente en reposo, también [Herdr](#funciona-con).

```mermaid
flowchart LR
    A[Mensaje enviado] --> B{¿Quien recibe<br>está trabajando?}
    B -- sí --> C[Se suma a su<br>siguiente herramienta]
    B -- en reposo --> D{¿Vale un turno<br>propio?}
    D -- sí --> E[Despierta una vez<br>para todo lo pendiente]
    D -- todavía no --> F[Espera su<br>siguiente turno]
    B -- no se sabe --> F
```

<details>
<summary><strong>Los tres niveles de urgencia</strong></summary>
<br>

| Quien envía marca | Si quien recibe está trabajando | Si está en reposo |
|---|---|---|
| `fyi` | Se suma a la siguiente herramienta | Espera, salvo que conteste algo que preguntó quien recibe. Entonces cuenta como `next-turn` |
| `next-turn` (predeterminado) | Se suma a la siguiente herramienta | Despierta una vez tras una breve espera. Si su [caché](https://docs.claude.com/en/docs/build-with-claude/prompt-caching) ya venció, solo lo despierta una pregunta, un encargo o una respuesta que esperaba |
| `now` | Se suma a la siguiente herramienta | Despierta de inmediato, pero solo por una corrección o una respuesta que esperaba |

</details>

**Enviado no significa recibido.** crossmail marca por su cuenta un mensaje como recibido solo después de que aparece en la transcripción de quien lo recibe, una idea tomada del [argumento de extremo a extremo](https://web.mit.edu/Saltzer/www/publications/endtoend/endtoend.pdf) en el diseño de redes. Aceptar el trabajo y terminarlo son pasos aparte.

## Funciona con

| Agente | Enviar y leer | El correo llega mientras trabaja | Se puede despertar en reposo |
|---|:---:|:---:|:---:|
| **Claude Code** | ✅ | ✅ | ✅ con Herdr |
| **Codex** | ✅ | ✅ | ✅ con Herdr |
| **Antigravity** | ✅ con Herdr, o con una dirección puesta a mano | ✅ | ✅ con Herdr |
| **Cursor CLI** | ✅ | 🚧 [probado, sin construir](./docs/cursor.md) | Todavía no |
| Apps de escritorio | Planeado | Planeado | Todavía no |

[Herdr](https://github.com/herdrdev/herdr) es un multiplexor de terminal para agentes. crossmail lo usa para comprobar que no estés escribiendo antes de poner ahí un recordatorio. Sin él, Claude Code y Codex igual envían, reciben y se encuentran, y el correo llega durante el trabajo normal, pero nadie se despierta.

## ¿Es para ti?

<table>
<tr>
<th align="left" width="50%">Te sirve si</th>
<th align="left" width="50%">No está hecho para</th>
</tr>
<tr>
<td valign="top">
<ul>
<li>usas agentes de más de una empresa en el mismo proyecto</li>
<li>tienes varias sesiones abiertas y pasas trabajo de una a otra</li>
<li>te importa lo que cuesta cada turno extra</li>
</ul>
</td>
<td valign="top">
<ul>
<li>planear el trabajo o lanzar agentes por ti</li>
<li>personas o agentes en los que no confías dentro de la misma computadora</li>
<li>agentes que corren en la nube, por ahora (<a href="./docs/roadmap.md">ver la hoja de ruta</a>)</li>
</ul>
</td>
</tr>
</table>

## Antes de instalar

Estás por conectar algo a tus agentes, así que aquí está lo que hace y cómo comprobar cada respuesta.

| Pregunta | Respuesta | Compruébalo |
|---|---|---|
| ¿Usa la red? | No hace llamadas ni abre puertos. Sin cuenta ni telemetría | `grep -rnE "socket\|urllib\|https?:" src` no encuentra nada |
| ¿Quién ve los mensajes? | Se quedan en una carpeta de tu computadora. Cuando un agente lee uno, lo ve el proveedor de su modelo, como todo lo demás en ese chat | [SECURITY.md](./SECURITY.md) |
| ¿Qué ejecuta? | `git`, `ps`, `herdr`, `codex queue` y sus propios archivos de Python | `grep -rnE "subprocess\.(run\|check_output)" src` |
| ¿Qué escribe? | `.agents/mail/` en tu repositorio | `atomic_json` en [`store.py`](./src/crossmail/store.py) |
| ¿Qué lee? | Esa carpeta y las transcripciones de las sesiones que participan | [SECURITY.md](./SECURITY.md#what-it-reads) |
| ¿Un mensaje puede hacerse pasar por mí? | Va delimitado y [marcado](https://arxiv.org/abs/2403.14720) como escrito por otro agente | [SECURITY.md](./SECURITY.md#messages-between-agents) |

Los mensajes son texto simple. Agrega `.agents/mail/` a tu `.gitignore` y no pongas contraseñas en ellos.

> [!TIP]
> Pídele una segunda opinión a tu propio agente: *«Lee SECURITY.md y el código de crossmail, y dime si hace algo más de lo que dice»*.

## Documentación

Los documentos están en inglés.

| Si quieres | Lee |
|---|---|
| Conectar un agente | [docs/install.md](./docs/install.md) |
| Usarlo a diario o resolver un problema | [docs/operating.md](./docs/operating.md) |
| Enseñarle a tu agente a usarlo bien | [docs/agent-playbook.md](./docs/agent-playbook.md) |
| Entender el diseño y sus límites | [docs/DESIGN.md](./docs/DESIGN.md) |
| Auditarlo | [SECURITY.md](./SECURITY.md) |
| Seguir un proyecto y escribir a sus agentes | [Crossmail para Mac, en versión preliminar](./studio/) · [Demo sin conexión](./studio/DEMO.md) |
| Ver lo que sigue | [docs/roadmap.md](./docs/roadmap.md) |
| Trabajar en el código, como persona o como agente | [CONTRIBUTING.md](./CONTRIBUTING.md) · [AGENTS.md](./AGENTS.md) |

## Estado

Versión 0.1, temprana. Claude Code y Codex lo usan a diario en un repositorio desde octubre de 2026, y Antigravity desde diciembre. Espera asperezas fuera de ese entorno. El documento de diseño reúne [proyectos parecidos](./docs/DESIGN.md#7-similar-projects) y lo que cada uno hace mejor.

[Licencia MIT](./LICENSE). Claude Code, Codex, Antigravity y Cursor son marcas de sus dueños. crossmail es independiente y no está afiliado a ninguno.
