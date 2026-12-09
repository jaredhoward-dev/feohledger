import type { MarketingMessages } from '../../messages';

// Spanish marketing slice: the apex landing page and "find your workspace".
// Lazy-loaded by `ensureSlices('marketing')` in store.svelte.ts; `satisfies
// MarketingMessages` makes a missing or extra key a compile error. Provider
// names are proper nouns and stay as written. Every figure is substantiated in
// docs/marketing-substantiation.md.
export const messages = {
	'marketing.nav.label': 'Principal',
	'marketing.nav.features': 'Funciones',
	'marketing.nav.how': 'Cómo funciona',
	'marketing.nav.pricing': 'Precios',
	'marketing.nav.signIn': 'Iniciar sesión',
	'marketing.nav.menu': 'Menú',
	'marketing.cta.create': 'Crear espacio de trabajo',
	'marketing.cta.short': 'Empezar gratis',

	'marketing.hero.eyebrow': 'Cuentas por pagar, automatizadas',
	'marketing.hero.title': 'Automatización de cuentas por pagar',
	'marketing.hero.titleAccent': 'que tu equipo financiero sí va a usar.',
	'marketing.hero.lede':
		'De la factura al pago en minutos, no en días. La IA lee tus facturas, las aprobaciones siguen tus reglas y las facturas aprobadas se contabilizan en tu ERP, con un reembolso típico del 1–2 % en los pagos a proveedores que aceptan tarjeta.',
	'marketing.hero.secondary': 'Ver cómo funciona',
	'marketing.hero.subNote': 'Gratis para empezar · Sin tarjeta de crédito · Alta por tu cuenta',

	'marketing.demo.status': 'Lista para revisión',
	'marketing.demo.matched': 'Conciliación a 3 vías',
	'marketing.demo.vendor': 'Proveedor',
	'marketing.demo.invoiceNo': 'N.º de factura',
	'marketing.demo.amount': 'Importe',
	'marketing.demo.due': 'Vence',
	'marketing.demo.glCode': 'Cuenta contable',
	'marketing.demo.glName': 'Coste de ventas',
	'marketing.demo.stamp': 'Aprobada · Pagada con tarjeta virtual',
	'marketing.demo.stage.capture': 'Captura',
	'marketing.demo.stage.extract': 'Lectura',
	'marketing.demo.stage.approve': 'Aprobación',
	'marketing.demo.stage.pay': 'Pago',

	'marketing.adapters.heading': 'Integraciones incluidas',

	'marketing.stats.rails': 'métodos de pago, de ACH a CHAPS',
	'marketing.stats.stepTypes': 'tipos de pasos de flujo de trabajo',
	'marketing.stats.languages': 'idiomas de la interfaz',
	'marketing.stats.rebateValue': '1–2 %',
	'marketing.stats.rebate': 'de reembolso típico si el proveedor acepta tarjeta',

	'marketing.features.eyebrow': 'Todo lo que necesitas',
	'marketing.features.heading': 'Una plataforma, de la captura al pago.',
	'marketing.features.lede':
		'La mayoría de los equipos combinan cuatro herramientas para capturar facturas, aprobarlas, conciliarlas y contabilizarlas en el ERP. FeohLedger lo hace todo en un solo lugar y funciona con los sistemas que ya usas.',
	'marketing.features.extract.title': 'Lectura de facturas con IA',
	'marketing.features.extract.body':
		'Sube un PDF o una foto. La IA lee cada campo y cada línea, e indica su grado de certeza en cada uno, para que tu equipo revise solo lo que hace falta revisar.',
	'marketing.features.approve.title': 'Flujos de aprobación',
	'marketing.features.approve.body':
		'Dirige las facturas según importe, proveedor o cuenta contable, sin escribir código. La segregación de funciones y un registro de auditoría completo vienen incluidos, y los aprobadores firman en la app, por correo o en el móvil, con avisos en Slack y Microsoft Teams.',
	'marketing.features.match.title': 'Conciliación con OC a 2 y 3 vías',
	'marketing.features.match.body':
		'Las facturas se concilian con las órdenes de compra y las recepciones de mercancía, dentro de las tolerancias que fijes. Las discrepancias van a la cola de excepciones, no a tu bandeja de entrada.',
	'marketing.features.erp.title': 'Sincronización con el ERP en ambos sentidos',
	'marketing.features.erp.body':
		'Las facturas aprobadas se contabilizan en NetSuite o Dynamics 365 Business Central, o en otros sistemas contables a través de Merge.dev. El estado del pago vuelve, así que tu ERP sigue siendo el sistema de referencia.',
	'marketing.features.card.title': 'Pagos con tarjeta virtual',
	'marketing.features.card.body':
		'Paga cada factura con su propia tarjeta virtual de un solo uso, emitida a través de Lithic o Nium, y obtén un reembolso típico del 1–2 % en los pagos a proveedores que aceptan tarjeta.',
	'marketing.features.exceptions.title': 'Cola de excepciones',
	'marketing.features.exceptions.body':
		'Duplicados, alertas de fraude, importes por encima del límite y proveedores sin verificar se marcan, se asignan y se resuelven en una sola cola, sin rebuscar en el correo. Un cambio en los datos bancarios de un proveedor espera la aprobación de una segunda persona, y cada cambio queda registrado. Una vez aprobado, las facturas aprobadas y pendientes de pago de ese proveedor quedan retenidas para revisión antes del pago.',

	'marketing.how.eyebrow': 'Cómo funciona',
	'marketing.how.heading': 'De la factura al libro mayor, en tres pasos.',
	'marketing.how.capture.title': 'Captura',
	'marketing.how.capture.body':
		'Reenvía las facturas por correo, súbelas o arrástralas, o hazles una foto con la app móvil. Funciona con PDF, imágenes y papel escaneado.',
	'marketing.how.route.title': 'Lectura y enrutado',
	'marketing.how.route.body':
		'La IA identifica el proveedor, el importe, la cuenta contable y las líneas. Tu flujo de trabajo envía la factura al aprobador adecuado de forma automática.',
	'marketing.how.pay.title': 'Pago y sincronización',
	'marketing.how.pay.body':
		'Las facturas aprobadas se contabilizan en tu ERP y se programan para pago por ACH, transferencia, cheque o tarjeta virtual.',

	'marketing.tally.eyebrow': 'Por qué cambian los equipos',
	'marketing.tally.heading': 'Hecho para finanzas, no solo vendido a finanzas.',
	'marketing.tally.lede':
		'La Hacienda inglesa saldaba una deuda con una tarja: un palo con muescas, partido a lo largo, una mitad para cada parte; la deuda quedaba pagada cuando las dos mitades coincidían. Ese sigue siendo el trabajo: la factura frente a la orden de compra, el pago frente al extracto. Todo aquí existe para que las dos mitades coincidan.',
	'marketing.tally.alt':
		'Una tarja dorada con muescas, partida a lo largo en dos mitades cuyas muescas coinciden entre sí.',
	'marketing.diff.ai.title': 'IA bajo tu control',
	'marketing.diff.ai.body':
		'Usa nuestra IA integrada o conecta tu propia cuenta de Claude, OpenAI o AWS Textract, con tus propias condiciones de conservación de datos. Si las facturas nunca deben salir de tus servidores, ejecuta allí la IA con Ollama.',
	'marketing.diff.connect.title': 'Funciona con lo que ya tienes',
	'marketing.diff.connect.body':
		'Tu ERP, tu banco, tu emisor de tarjetas y tu correo siguen donde están: FeohLedger se conecta a cada uno. Si más adelante cambias de proveedor, tus reglas de aprobación y tu historial se mantienen.',
	'marketing.diff.cards.title': 'Tarjetas que te devuelven dinero',
	'marketing.diff.cards.body':
		'Los pagos con tarjeta virtual a través de Lithic o Nium generan un reembolso típico del 1–2 %. Si {monthly} al mes en facturas pasaran a pagarse con tarjeta, volverían a tu presupuesto entre {low} y {high} al año.',
	'marketing.diff.cards.note':
		'Ejemplo ilustrativo. El reembolso depende de la tarifa que negocies, de cuánto gasto pase a tarjeta y de qué proveedores la acepten.',
	'marketing.diff.mobile.title': 'Móvil sin concesiones',
	'marketing.diff.mobile.body':
		'Apps nativas para iOS y Android con captura por cámara, acceso biométrico, aprobación con un deslizamiento y modo sin conexión. Los aprobadores pueden despejar la cola desde la sala de espera del aeropuerto.',

	'marketing.final.heading': 'Tu espacio de trabajo, listo en minutos.',
	'marketing.final.body':
		'Elige la dirección de tu espacio de trabajo, confirma tu correo y define tu contraseña desde el enlace que te enviamos. El plan Free no pide tarjeta, ni contrato, ni llamada comercial.',

	'marketing.footer.label': 'Pie de página',
	'marketing.footer.copyright': '© {year} {product}.',

	'marketing.findWorkspace.pageTitle': 'Iniciar sesión — {product}',
	'marketing.findWorkspace.heading': 'Inicia sesión en tu espacio de trabajo',
	'marketing.findWorkspace.subtitle':
		'Cada empresa inicia sesión en la dirección de su propio espacio de trabajo. Escribe la tuya y te llevamos a su página de inicio de sesión.',
	'marketing.findWorkspace.subtitleErpConnect':
		"Para conectar {erp} con {product}, escribe la dirección de tu espacio de trabajo. Te llevamos a su página de inicio de sesión y después a la configuración del sistema contable.",
	'marketing.findWorkspace.label': 'Dirección del espacio de trabajo',
	'marketing.findWorkspace.hint':
		'Está en tu correo de bienvenida y en el enlace de cualquier correo que te haya enviado tu espacio de trabajo.',
	'marketing.findWorkspace.submit': 'Continuar',
	'marketing.findWorkspace.going': 'Abriendo {host}…',
	'marketing.findWorkspace.problem.empty': 'Escribe la dirección de tu espacio de trabajo.',
	'marketing.findWorkspace.problem.startLetter': 'La dirección de un espacio de trabajo empieza por una letra.',
	'marketing.findWorkspace.problem.characters':
		'Escribe solo la primera parte de la dirección: minúsculas, números y guiones.',
	'marketing.findWorkspace.problem.tooShort': 'La dirección de un espacio de trabajo tiene al menos 3 caracteres.',
	'marketing.findWorkspace.problem.tooLong': 'La dirección de un espacio de trabajo tiene como máximo 30 caracteres.',
	'marketing.findWorkspace.problem.endHyphen': 'La dirección de un espacio de trabajo no puede terminar en guion.',
	'marketing.findWorkspace.problem.doubleHyphen':
		'La dirección de un espacio de trabajo no puede tener dos guiones seguidos.',
	'marketing.findWorkspace.ownDomain': 'Parece la dirección propia de tu empresa. {link}',
	'marketing.findWorkspace.ownDomainLink': 'Iniciar sesión en {host}',
	'marketing.findWorkspace.configError':
		'No pudimos cargar los datos de inicio de sesión. Comprueba tu conexión e inténtalo de nuevo.',
	'marketing.findWorkspace.retry': 'Reintentar',
	'marketing.findWorkspace.lost':
		'¿No la encuentras? Pregunta a alguien de tu equipo que ya inicie sesión: la dirección aparece en la barra de direcciones de su navegador.',
	'marketing.findWorkspace.noWorkspace': '¿Nuevo en {product}? {create}',
	'marketing.findWorkspace.panelHeading': 'Por qué te pedimos la dirección',
	'marketing.findWorkspace.panelBody':
		"Cada empresa tiene su propio espacio de trabajo, con su propio inicio de sesión. Esta página nunca muestra a qué espacio de trabajo pertenece un correo: si olvidó el suyo, se lo enviamos a esa dirección, así que nadie puede usar esta página para averiguar dónde trabaja alguien.",
	'marketing.findWorkspace.lookup.heading': "¿Olvidó la dirección de su espacio de trabajo?",
	'marketing.findWorkspace.lookup.intro': "Introduzca el correo con el que inicia sesión. Si tiene una cuenta, le enviaremos un enlace a la página de inicio de sesión de su espacio de trabajo.",
	'marketing.findWorkspace.lookup.label': "Correo electrónico",
	'marketing.findWorkspace.lookup.submit': "Enviarme la dirección de mi espacio de trabajo",
	'marketing.findWorkspace.lookup.sending': "Enviando…",
	'marketing.findWorkspace.lookup.invalid': "Introduzca un correo electrónico válido.",
	'marketing.findWorkspace.lookup.failed': "No pudimos enviarlo. Compruebe su conexión e inténtelo de nuevo.",
	'marketing.findWorkspace.lookup.sentHeading': "Revise su correo",
	'marketing.findWorkspace.lookup.sent': "Si {email} tiene una cuenta, le hemos enviado un enlace a la página de inicio de sesión de su espacio de trabajo. Puede tardar unos minutos; revise también la carpeta de spam.",
	'marketing.findWorkspace.lookup.again': "Usar otra dirección",
	'marketing.footer.findWorkspace': "¿Olvidó su espacio de trabajo?",

	'marketing.erpDisconnected.pageTitle': "{erp} desconectado — {product}",
	'marketing.erpDisconnected.heading': "{erp} está desconectado de {product}",
	'marketing.erpDisconnected.what': "Tu empresa de {erp} ya no está conectada a {product}. {product} ya no puede leer de ella cuentas, proveedores ni pagos, ni enviarle facturas.",
	'marketing.erpDisconnected.kept': "No se ha borrado nada. Las facturas que {product} ya envió siguen en {erp}, y tus facturas, proveedores y aprobaciones siguen en {product}. No podrás enviar facturas a {erp} hasta que vuelva a estar conectado.",
	'marketing.erpDisconnected.againHeading': "¿Querías desconectarlo?",
	'marketing.erpDisconnected.again': "Si no, un administrador del espacio de trabajo puede volver a conectarlo: inicia sesión en tu espacio de trabajo y conecta {erp} en {nav}.",
	'marketing.erpDisconnected.reconnect': "Volver a conectar {erp}",
	'marketing.erpDisconnected.home': "Ir a {product}",
	'marketing.erpDisconnected.support': "¿Preguntas? Escribe a {mail}.",
	'marketing.footer.androidApp': "App para Android",
	'marketing.download.pageTitle': "{product} para Android",
	'marketing.download.heading': "{product} para Android",
	'marketing.download.lede': "Apruebe facturas, resuelva excepciones y consulte pagos desde su teléfono. La app llegará pronto a Google Play; mientras tanto, instálela desde esta página.",
	'marketing.download.loading': "Comprobando la última versión…",
	'marketing.download.loadFailed': "No se pudo comprobar la última versión.",
	'marketing.download.none': "La app para Android aún no está disponible para descargar. Vuelva pronto.",
	'marketing.download.version': "Versión {version}",
	'marketing.download.button': "Descargar para Android (APK)",
	'marketing.download.shaLabel': "Suma de comprobación SHA-256",
	'marketing.download.shaHint': "Para comprobar que el archivo es el que publicamos, compare este valor con el SHA-256 del archivo descargado.",
	'marketing.download.installHeading': "Instalación",
	'marketing.download.step.open': "En su teléfono Android, abra esta página en el navegador y toque Descargar.",
	'marketing.download.step.allow': "Abra el archivo descargado. Android pregunta si su navegador puede instalar apps: toque Ajustes, active «Permitir de esta fuente» y vuelva atrás.",
	'marketing.download.step.warning': "Android avisa de que la app no procede de Google Play, y Play Protect puede ofrecer analizarla. {product} está firmada por nosotros: toque Instalar.",
	'marketing.download.step.signIn': "Abra {product} e inicie sesión con la dirección de su espacio de trabajo.",
	'marketing.download.updatesHeading': "Actualizaciones",
	'marketing.download.updates': "{product} le avisa cuando hay una versión nueva y le trae de vuelta a esta página. La versión de Google Play está firmada con la misma clave, así que, cuando esté publicada, se instalará sobre esta sin desinstalarla.",
	'marketing.download.iphoneHeading': "iPhone",
	'marketing.download.iphone': "{product} para iPhone llegará pronto a la App Store.",
	'marketing.download.privacy': "Al pulsar el botón de descarga, la app se descarga desde GitHub, que aloja el archivo, por lo que GitHub ve su dirección IP. Hasta que lo pulse, esta página no contacta con GitHub.",
	'marketing.download.home': "Ir a {product}",

	// ── Public website pages (docs/decisions.md §711) ───────────────────
	"marketing.footer.bookkeepingFirms": "Para despachos contables",
	"marketing.footer.multiClient": "Cuentas por pagar multicliente",
	"marketing.footer.emailApproval": "Aprobar facturas por correo",
	"marketing.seo.homeTitle": "FeohLedger — Software de automatización de cuentas por pagar",
	"marketing.seo.homeDescription": "La IA lee sus facturas, las aprobaciones siguen sus reglas y las facturas aprobadas se registran en QuickBooks Online, Xero y los demás sistemas contables que usa. Planes mensuales fijos con usuarios ilimitados.",
	"marketing.seo.pricingTitle": "Precios — FeohLedger, software de cuentas por pagar",
	"marketing.seo.pricingDescription": "Planes mensuales fijos por espacio de trabajo con usuarios ilimitados, empezando por un plan gratuito. Vea qué incluye cada plan y qué ocurre al superar su cupo de facturas leídas por IA.",
	"marketing.pricingPage.heading": "Precios del software de cuentas por pagar",
	"marketing.pricingPage.lede": "Cada plan es un precio mensual fijo por espacio de trabajo, con usuarios ilimitados. Empiece gratis y cambie de plan cuando necesite más.",
	"marketing.landingPage.englishOnly": "Esta página está en inglés.",
	"marketing.landingPage.questions": "Preguntas",
	"marketing.landingPage.related": "Siga leyendo"
} satisfies MarketingMessages;
