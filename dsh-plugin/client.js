window.__ModuleLoader__.load({
  id: `dsh-codegraph`,
  factory: require => {
    var module = { exports: {} };
    var exports = module.exports;
    Object.defineProperty(exports, Symbol.toStringTag, { value: `Module` });

    // The shell supplies React from its module table; some builds expose it as
    // the module itself, others under `default`.
    const reactSeed = require(`react`);
    const react = reactSeed?.default ?? reactSeed;

    /** Slot name the chat view declares for code fences. */
    const SLOT = `conversation.chat.markdown.fence`;
    /** Locale namespace owned by this plugin. */
    const NS = `dsh-codegraph`;

    /** Dictionaries for the two locales the shell ships; unknown locales fall back to English. */
    const MESSAGES = {
      en: {
        'why.label': `Why?`,
        'why.title': `Add a question about this code to the chat draft`,
        'why.drafted': 'Added to draft',
        'why.ask': 'Why is this code written this way?',
        'why.locate': 'Find the matching source in this project and use CodeGraph to look up the recorded reason. If several locations match, show the candidates.',
        'why.hint': 'Possible source',
        'why.copied': `Copied — paste it into the chat input`,
        'why.failed': `Copy failed — select the code and press Ctrl+C`,
      },
      zh: {
        'why.label': `为什么这样写？`,
        'why.title': `将关于这段代码的问题加入输入框`,
        'why.drafted': '已加入草稿',
        'why.ask': '这段代码为什么这样写？',
        'why.locate': '请在当前项目里找到对应位置，用 CodeGraph 查询项目记录的原因。如果有多个匹配位置，请列出候选。',
        'why.hint': '可能的源码位置',
        'why.copied': `已复制 — 粘贴到输入框发送`,
        'why.failed': `复制失败 — 手动选中代码 Ctrl+C`,
      },
    };

    /** Fallback used when no locale service is installed (degraded hosts, tests). */
    function fallbackText(key) {
      return MESSAGES.en[key] ?? key;
    }

    function whyQuestion(code, lang, tr = fallbackText, meta) {
      const source = typeof code === 'string' ? code : '';
      const tick = String.fromCharCode(96);
      let fenceLength = 3;
      for (const match of source.matchAll(new RegExp(tick + '+', 'g'))) {
        fenceLength = Math.max(fenceLength, match[0].length + 1);
      }
      const fence = tick.repeat(fenceLength);
      const kind = /^[a-z0-9_-]+$/i.test(lang || '') ? lang : '';
      const hint = typeof meta === 'string' ? meta.trim().match(/^[^\r\n`<>]+:\d+$/)?.[0] : '';
      return [
        tr('why.ask'),
        hint ? tr('why.hint') + ' · ' + hint : '',
        source ? fence + kind + '\n' + source + '\n' + fence : '',
        tr('why.locate'),
      ].filter(Boolean).join('\n\n');
    }

    function tryAppendDraft(ctx, sessionId, prompt) {
      if (!sessionId) return false;
      try {
        const sessions = ctx.get?.('sessions');
        const binding = sessions?.binding(sessionId);
        const scope = binding && sessions.scope(sessionId);
        const input = scope?.get('conversation')?.input;
        if (input?.requestDraftInitialization(binding, { prompt, whenDraftExists: 'append' }) !== 'applied') return false;
        try { input.for(scope).focus(); } catch { /* The question is already in the draft. */ }
        return true;
      } catch {
        return false;
      }
    }

    /**
     * Wrap a rendered code fence with a question button.
     *
     * A `kind: 'hoc'` contribution is an ordinary component: the renderer calls it
     * with the next inner layer (or the default renderer) in `children`, so this
     * wraps that child rather than re-implementing the fence. Syntax highlighting
     * and streaming stay with the host.
     *
     * While a fence is still streaming its text is incomplete, so the button is
     * withheld until the block is final. Math and diff/patch fences are not source
     * code and keep their native rendering untouched.
     */
    function CodeFenceLayer(props) {
      const { code, lang, meta, streaming, children, t, sessionId, appendDraft } = props;
      const [notice, setNotice] = react.useState(null);
      const [hover, setHover] = react.useState(false);
      const timer = react.useRef(null);

      react.useEffect(
        () => () => {
          if (timer.current !== null) clearTimeout(timer.current);
        },
        [],
      );

      const tr = react.useCallback(
        key => (typeof t === `function` ? t(key) : fallbackText(key)),
        [t],
      );

      const text = typeof code === `string` ? code : ``;
      const isSource = lang !== `math` && lang !== `diff` && lang !== `patch`;
      const visible = isSource && streaming !== true && text.trim().length > 0;

      const onClick = react.useCallback(
        async event => {
          event.preventDefault();
          event.stopPropagation();
          const question = whyQuestion(code, lang, tr, meta);
          if (appendDraft(sessionId, question)) {
            setNotice(tr(`why.drafted`));
          } else {
            try {
              await navigator.clipboard.writeText(question);
              setNotice(tr(`why.copied`));
            } catch {
              setNotice(tr(`why.failed`));
            }
          }
          if (timer.current !== null) clearTimeout(timer.current);
          timer.current = setTimeout(() => {
            timer.current = null;
            setNotice(null);
          }, 4000);
        },
        [code, lang, meta, tr, sessionId, appendDraft],
      );

      if (!visible) return children ?? null;

      return react.createElement(
        `div`,
        {
          'data-codegraph-why': `fence`,
          style: {
            display: `flex`,
            flexDirection: `column`,
            alignItems: `flex-start`,
            gap: `4px`,
          },
        },
        react.createElement(
          `button`,
          {
            type: `button`,
            'data-codegraph-why-button': ``,
            'aria-label': tr(`why.title`),
            title: tr(`why.title`),
            onClick,
            onMouseEnter: () => setHover(true),
            onMouseLeave: () => setHover(false),
            style: {
              padding: `1px 8px`,
              fontSize: `11px`,
              lineHeight: `18px`,
              borderRadius: `6px`,
              border: `1px solid var(--dsw-alias-border-l1, #d0d0d0)`,
              background: hover
                ? `var(--dsw-alias-bg-layer-2, #f0f0f0)`
                : `transparent`,
              color: hover
                ? `var(--dsw-alias-brand-primary, #555555)`
                : `var(--dsw-alias-label-secondary, #666666)`,
              cursor: `pointer`,
              transition: `background 120ms, color 120ms`,
              fontFamily: `inherit`,
              whiteSpace: `nowrap`,
            },
          },
          notice ?? tr(`why.label`),
        ),
        children,
      );
    }

    /**
     * Register the fence layer and its strings.
     *
     * `inject` declares `slots` and `locale` because cordis refuses a service read
     * that was not declared. Every step degrades independently: a host without the
     * locale service still gets the button with built-in English text, and a host
     * without the fence slot simply gets no UI.
     */
    function apply(ctx) {
      try {
        if (typeof document !== `undefined`) {
          document.documentElement.dataset.codegraph = `applied`;
          document.documentElement.dataset.codegraphServices = [
            ctx.slots ? `slots` : null,
            ctx.locale ? `locale` : null,
          ].filter(Boolean).join(`,`);
        }
      } catch {
        // A missing document means a non-browser host; nothing to mark.
      }

      const hasLocale = ctx.locale !== undefined && ctx.locale !== null
        && typeof ctx.locale.register === `function`;
      if (hasLocale) {
        const register = () => ctx.locale.register(NS, MESSAGES);
        if (typeof ctx.effect === `function`) ctx.effect(register, `codegraph: locale dictionaries`);
        else register();
      }

      if (ctx.slots === undefined || ctx.slots === null) return;

      const appendDraft = (sessionId, question) => tryAppendDraft(ctx, sessionId, question);
      const Fence = props => CodeFenceLayer({ ...props, appendDraft });
      ctx.slots.inject(SLOT, () => {
        try {
          return ctx.slots.register(
            {
              name: SLOT,
              id: `codegraph.why-fence`,
              order: 1000,
              ...(hasLocale ? { locale: NS } : {}),
            },
            Fence,
          );
        } catch {
          return () => {};
        }
      });
    }

    const inject = [`slots`, `locale`];

    module.exports.apply = apply;
    module.exports.inject = inject;
    module.exports.whyQuestion = whyQuestion;
    module.exports.MESSAGES = MESSAGES;
    return module.exports;
  },
});
