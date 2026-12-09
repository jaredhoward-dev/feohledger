import type { MarketingMessages } from '../../messages';

// Brazilian Portuguese marketing slice: the apex landing page and "find your
// workspace". Lazy-loaded by `ensureSlices('marketing')` in store.svelte.ts;
// `satisfies MarketingMessages` makes a missing or extra key a compile error.
// Provider names are proper nouns and stay as written. Every figure is
// substantiated in docs/marketing-substantiation.md.
export const messages = {
	'marketing.nav.label': 'Principal',
	'marketing.nav.features': 'Recursos',
	'marketing.nav.how': 'Como funciona',
	'marketing.nav.pricing': 'Preços',
	'marketing.nav.signIn': 'Entrar',
	'marketing.nav.menu': 'Menu',
	'marketing.cta.create': 'Criar espaço de trabalho',
	'marketing.cta.short': 'Comece grátis',

	'marketing.hero.eyebrow': 'Contas a pagar, automatizadas',
	'marketing.hero.title': 'Automação de contas a pagar',
	'marketing.hero.titleAccent': 'que sua equipe financeira vai querer usar.',
	'marketing.hero.lede':
		'Da fatura ao pagamento em minutos, não em dias. A IA lê suas faturas, as aprovações seguem suas regras e as faturas aprovadas são lançadas no seu ERP — com um reembolso típico de 1–2% nos pagamentos a fornecedores que aceitam cartão.',
	'marketing.hero.secondary': 'Veja como funciona',
	'marketing.hero.subNote': 'Grátis para começar · Sem cartão de crédito · Cadastro por conta própria',

	'marketing.demo.status': 'Pronta para revisão',
	'marketing.demo.matched': 'Conciliação em 3 vias',
	'marketing.demo.vendor': 'Fornecedor',
	'marketing.demo.invoiceNo': 'Nº da fatura',
	'marketing.demo.amount': 'Valor',
	'marketing.demo.due': 'Vencimento',
	'marketing.demo.glCode': 'Conta contábil',
	'marketing.demo.glName': 'Custo das mercadorias',
	'marketing.demo.stamp': 'Aprovada · Paga com cartão virtual',
	'marketing.demo.stage.capture': 'Captura',
	'marketing.demo.stage.extract': 'Leitura',
	'marketing.demo.stage.approve': 'Aprovação',
	'marketing.demo.stage.pay': 'Pagamento',

	'marketing.adapters.heading': 'Integrações incluídas',

	'marketing.stats.rails': 'meios de pagamento, do ACH ao CHAPS',
	'marketing.stats.stepTypes': 'tipos de etapa de fluxo de trabalho',
	'marketing.stats.languages': 'idiomas da interface',
	'marketing.stats.rebateValue': '1–2%',
	'marketing.stats.rebate': 'de reembolso típico quando o fornecedor aceita cartão',

	'marketing.features.eyebrow': 'Tudo de que você precisa',
	'marketing.features.heading': 'Uma plataforma, da captura ao pagamento.',
	'marketing.features.lede':
		'A maioria das equipes junta quatro ferramentas para capturar faturas, aprovar, conciliar e lançar no ERP. O FeohLedger faz tudo em um só lugar e funciona com os sistemas que você já usa.',
	'marketing.features.extract.title': 'Leitura de faturas com IA',
	'marketing.features.extract.body':
		'Envie um PDF ou uma foto. A IA lê cada campo e cada item e mostra o grau de certeza de cada um, para sua equipe conferir só o que precisa ser conferido.',
	'marketing.features.approve.title': 'Fluxos de aprovação',
	'marketing.features.approve.body':
		'Direcione as faturas por valor, fornecedor ou conta contábil, sem escrever código. Segregação de funções e trilha de auditoria completa já vêm incluídas, e os aprovadores aprovam no app, por e-mail ou no celular, com alertas no Slack e no Microsoft Teams.',
	'marketing.features.match.title': 'Conciliação com pedido em 2 e 3 vias',
	'marketing.features.match.body':
		'As faturas são conciliadas com pedidos de compra e recebimentos de mercadorias, dentro das tolerâncias que você definir. As divergências vão para a fila de exceções, não para a sua caixa de entrada.',
	'marketing.features.erp.title': 'Sincronização com o ERP nos dois sentidos',
	'marketing.features.erp.body':
		'As faturas aprovadas são lançadas no NetSuite ou no Dynamics 365 Business Central, ou em outros sistemas contábeis pelo Merge.dev. O status do pagamento volta, e o seu ERP continua sendo o sistema de referência.',
	'marketing.features.card.title': 'Pagamentos com cartão virtual',
	'marketing.features.card.body':
		'Pague cada fatura com um cartão virtual de uso único, emitido pela Lithic ou pela Nium, e ganhe um reembolso típico de 1–2% nos pagamentos a fornecedores que aceitam cartão.',
	'marketing.features.exceptions.title': 'Fila de exceções',
	'marketing.features.exceptions.body':
		'Duplicidades, alertas de fraude, valores acima do limite e fornecedores não verificados são sinalizados, atribuídos e resolvidos em uma única fila — sem garimpar o e-mail. Uma alteração nos dados bancários de um fornecedor aguarda a aprovação de uma segunda pessoa, e toda alteração fica registrada. Depois de aprovada, as faturas aprovadas e ainda não pagas desse fornecedor ficam retidas para conferência antes do pagamento.',

	'marketing.how.eyebrow': 'Como funciona',
	'marketing.how.heading': 'Da fatura ao razão, em três etapas.',
	'marketing.how.capture.title': 'Captura',
	'marketing.how.capture.body':
		'Encaminhe as faturas por e-mail, envie ou arraste os arquivos, ou tire uma foto no app móvel. PDFs, imagens e papel digitalizado funcionam.',
	'marketing.how.route.title': 'Leitura e encaminhamento',
	'marketing.how.route.body':
		'A IA identifica o fornecedor, o valor, a conta contábil e os itens. Seu fluxo envia a fatura automaticamente para o aprovador certo.',
	'marketing.how.pay.title': 'Pagamento e sincronização',
	'marketing.how.pay.body':
		'As faturas aprovadas são lançadas no seu ERP e agendadas para pagamento por ACH, transferência, cheque ou cartão virtual.',

	'marketing.tally.eyebrow': 'Por que as equipes mudam',
	'marketing.tally.heading': 'Feito para o financeiro, não só vendido para ele.',
	'marketing.tally.lede':
		'O Tesouro inglês quitava uma dívida com um bastão de contagem: um pedaço de madeira entalhado, partido ao meio no comprimento, uma metade para cada parte — a dívida estava paga quando as metades se encaixavam. O trabalho ainda é esse: a fatura contra o pedido, o pagamento contra o extrato. Tudo aqui existe para que as metades se encaixem.',
	'marketing.tally.alt':
		'Um bastão de contagem dourado e entalhado, partido no comprimento em duas metades cujos entalhes se alinham.',
	'marketing.diff.ai.title': 'IA sob o seu controle',
	'marketing.diff.ai.body':
		'Use a nossa IA integrada ou conecte sua própria conta da Claude, OpenAI ou AWS Textract, com suas próprias regras de retenção de dados. Se as faturas nunca puderem sair dos seus servidores, rode a IA neles com o Ollama.',
	'marketing.diff.connect.title': 'Funciona com o que você já usa',
	'marketing.diff.connect.body':
		'Seu ERP, seu banco, seu emissor de cartões e seu e-mail continuam onde estão — o FeohLedger se conecta a cada um. Se trocar algum desses fornecedores depois, suas regras de aprovação e seu histórico continuam no lugar.',
	'marketing.diff.cards.title': 'Cartões que dão retorno',
	'marketing.diff.cards.body':
		'Pagamentos com cartão virtual pela Lithic ou pela Nium rendem um reembolso típico de 1–2%. Se {monthly} por mês em faturas passassem para o cartão, voltariam ao seu orçamento de {low} a {high} por ano.',
	'marketing.diff.cards.note':
		'Exemplo ilustrativo. O reembolso depende da taxa negociada, de quanto do gasto passa para o cartão e de quais fornecedores o aceitam.',
	'marketing.diff.mobile.title': 'Mobile sem concessões',
	'marketing.diff.mobile.body':
		'Apps nativos para iOS e Android com captura pela câmera, login biométrico, aprovação com um deslizar e modo offline. Os aprovadores destravam o contas a pagar até da sala de embarque.',

	'marketing.final.heading': 'Seu espaço de trabalho pronto em minutos.',
	'marketing.final.body':
		'Escolha o endereço do seu espaço de trabalho, confirme seu e-mail e defina sua senha pelo link que enviamos. O plano Free dispensa cartão, contrato e conversa com vendas.',

	'marketing.footer.label': 'Rodapé',
	'marketing.footer.copyright': '© {year} {product}.',

	'marketing.findWorkspace.pageTitle': 'Entrar — {product}',
	'marketing.findWorkspace.heading': 'Entre no seu espaço de trabalho',
	'marketing.findWorkspace.subtitle':
		'Cada empresa entra pelo endereço do próprio espaço de trabalho. Digite o seu e levamos você à página de login dele.',
	'marketing.findWorkspace.subtitleErpConnect':
		"Para conectar o {erp} ao {product}, digite o endereço do seu espaço de trabalho. Levamos você à página de login dele e depois às configurações do sistema contábil.",
	'marketing.findWorkspace.label': 'Endereço do espaço de trabalho',
	'marketing.findWorkspace.hint':
		'Ele está no seu e-mail de boas-vindas e no link de qualquer e-mail que o seu espaço de trabalho tenha enviado.',
	'marketing.findWorkspace.submit': 'Continuar',
	'marketing.findWorkspace.going': 'Abrindo {host}…',
	'marketing.findWorkspace.problem.empty': 'Digite o endereço do seu espaço de trabalho.',
	'marketing.findWorkspace.problem.startLetter': 'O endereço de um espaço de trabalho começa com uma letra.',
	'marketing.findWorkspace.problem.characters':
		'Digite só a primeira parte do endereço — letras minúsculas, números e hifens.',
	'marketing.findWorkspace.problem.tooShort': 'O endereço de um espaço de trabalho tem pelo menos 3 caracteres.',
	'marketing.findWorkspace.problem.tooLong': 'O endereço de um espaço de trabalho tem no máximo 30 caracteres.',
	'marketing.findWorkspace.problem.endHyphen': 'O endereço de um espaço de trabalho não pode terminar com hífen.',
	'marketing.findWorkspace.problem.doubleHyphen':
		'O endereço de um espaço de trabalho não pode ter dois hifens seguidos.',
	'marketing.findWorkspace.ownDomain': 'Parece o endereço próprio da sua empresa. {link}',
	'marketing.findWorkspace.ownDomainLink': 'Entrar em {host}',
	'marketing.findWorkspace.configError':
		'Não foi possível carregar os dados de login. Verifique sua conexão e tente de novo.',
	'marketing.findWorkspace.retry': 'Tentar de novo',
	'marketing.findWorkspace.lost':
		'Não encontrou? Pergunte a alguém da equipe que já entra: o endereço aparece na barra de endereços do navegador.',
	'marketing.findWorkspace.noWorkspace': 'Novo no {product}? {create}',
	'marketing.findWorkspace.panelHeading': 'Por que pedimos o endereço',
	'marketing.findWorkspace.panelBody':
		"Cada empresa tem seu próprio espaço de trabalho, com login próprio. Esta página nunca mostra a qual espaço de trabalho um e-mail pertence: se você esqueceu o seu, nós o enviamos para esse endereço — assim, ninguém consegue usar esta página para descobrir onde alguém trabalha.",
	'marketing.findWorkspace.lookup.heading': "Esqueceu o endereço do seu espaço de trabalho?",
	'marketing.findWorkspace.lookup.intro': "Digite o e-mail com que você entra. Se ele tiver uma conta, enviaremos a ele um link para a página de login do espaço de trabalho.",
	'marketing.findWorkspace.lookup.label': "E-mail",
	'marketing.findWorkspace.lookup.submit': "Enviar o endereço do meu espaço de trabalho",
	'marketing.findWorkspace.lookup.sending': "Enviando…",
	'marketing.findWorkspace.lookup.invalid': "Digite um e-mail válido.",
	'marketing.findWorkspace.lookup.failed': "Não conseguimos enviar. Verifique sua conexão e tente novamente.",
	'marketing.findWorkspace.lookup.sentHeading': "Verifique seu e-mail",
	'marketing.findWorkspace.lookup.sent': "Se {email} tiver uma conta, enviamos a ele um link para a página de login do espaço de trabalho. Pode levar alguns minutos — verifique também a pasta de spam.",
	'marketing.findWorkspace.lookup.again': "Usar outro endereço",
	'marketing.footer.findWorkspace': "Esqueceu seu espaço de trabalho?",

	'marketing.erpDisconnected.pageTitle': "{erp} desconectado — {product}",
	'marketing.erpDisconnected.heading': "O {erp} está desconectado do {product}",
	'marketing.erpDisconnected.what': "Sua empresa no {erp} não está mais conectada ao {product}. O {product} não consegue mais ler contas, fornecedores ou pagamentos dela, nem enviar faturas para ela.",
	'marketing.erpDisconnected.kept': "Nada foi apagado. As faturas que o {product} já enviou continuam no {erp}, e suas faturas, fornecedores e aprovações continuam no {product}. Não será possível enviar faturas ao {erp} até ele ser conectado de novo.",
	'marketing.erpDisconnected.againHeading': "Você queria desconectar?",
	'marketing.erpDisconnected.again': "Se não, um administrador do espaço de trabalho pode conectar de novo: entre no seu espaço de trabalho e conecte o {erp} em {nav}.",
	'marketing.erpDisconnected.reconnect': "Conectar o {erp} de novo",
	'marketing.erpDisconnected.home': "Ir para o {product}",
	'marketing.erpDisconnected.support': "Dúvidas? Escreva para {mail}.",
	'marketing.footer.androidApp': "App para Android",
	'marketing.download.pageTitle': "{product} para Android",
	'marketing.download.heading': "{product} para Android",
	'marketing.download.lede': "Aprove faturas, resolva exceções e acompanhe pagamentos pelo celular. O app está a caminho do Google Play; até lá, instale-o por esta página.",
	'marketing.download.loading': "Verificando a versão mais recente…",
	'marketing.download.loadFailed': "Não foi possível verificar a versão mais recente.",
	'marketing.download.none': "O app para Android ainda não está disponível para download. Volte em breve.",
	'marketing.download.version': "Versão {version}",
	'marketing.download.button': "Baixar para Android (APK)",
	'marketing.download.shaLabel': "Checksum SHA-256",
	'marketing.download.shaHint': "Para confirmar que o arquivo é o que publicamos, compare este valor com o SHA-256 do arquivo baixado.",
	'marketing.download.installHeading': "Como instalar",
	'marketing.download.step.open': "No seu celular Android, abra esta página no navegador e toque em Baixar.",
	'marketing.download.step.allow': "Abra o arquivo baixado. O Android pergunta se o navegador pode instalar apps: toque em Configurações, ative “Permitir desta fonte” e volte.",
	'marketing.download.step.warning': "O Android avisa que o app não vem do Google Play, e o Play Protect pode oferecer uma verificação. O {product} é assinado por nós: toque em Instalar.",
	'marketing.download.step.signIn': "Abra o {product} e entre com o endereço do seu espaço de trabalho.",
	'marketing.download.updatesHeading': "Atualizações",
	'marketing.download.updates': "O {product} avisa quando há uma versão mais nova e traz você de volta a esta página. A versão do Google Play é assinada com a mesma chave; quando estiver disponível, ela se instala sobre esta sem desinstalar.",
	'marketing.download.iphoneHeading': "iPhone",
	'marketing.download.iphone': "O {product} para iPhone está chegando à App Store.",
	'marketing.download.privacy': "Ao clicar no botão de download, o app é baixado do GitHub, que hospeda o arquivo, e o GitHub vê seu endereço IP. Até você clicar, esta página não entra em contato com o GitHub.",
	'marketing.download.home': "Ir para o {product}",

	// ── Public website pages (docs/decisions.md §711) ───────────────────
	"marketing.footer.bookkeepingFirms": "Para escritórios de contabilidade",
	"marketing.footer.multiClient": "Contas a pagar multicliente",
	"marketing.footer.emailApproval": "Aprovar contas por e-mail",
	"marketing.seo.homeTitle": "FeohLedger — Software de automação de contas a pagar",
	"marketing.seo.homeDescription": "A IA lê suas faturas, as aprovações seguem suas regras e as contas aprovadas são lançadas no QuickBooks Online, no Xero e nos outros sistemas contábeis que você usa. Planos mensais fixos com usuários ilimitados.",
	"marketing.seo.pricingTitle": "Preços — FeohLedger, software de contas a pagar",
	"marketing.seo.pricingDescription": "Planos mensais fixos por espaço de trabalho com usuários ilimitados, a começar por um plano gratuito. Veja o que cada plano inclui e o que acontece depois da franquia de faturas lidas pela IA.",
	"marketing.pricingPage.heading": "Preços do software de contas a pagar",
	"marketing.pricingPage.lede": "Todo plano é um preço mensal fixo por espaço de trabalho, com usuários ilimitados. Comece grátis e mude de plano quando precisar de mais.",
	"marketing.landingPage.englishOnly": "Esta página está em inglês.",
	"marketing.landingPage.questions": "Perguntas",
	"marketing.landingPage.related": "Leia também"
} satisfies MarketingMessages;
