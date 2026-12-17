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
        'why.title': `Copy a question asking why this code is written this way`,
        'why.copied': `Copied — paste it into the chat input`,
        'why.failed': `Copy failed — select the code and press Ctrl+C`,
      },
      zh: {
        'why.label': `为什么这样写？`,
        'why.title': `复制一个提问：这段代码为什么这样写`,
        'why.copied': `已复制 — 粘贴到输入框发送`,
        'why.failed': `复制失败 — 手动选中代码 Ctrl+C`,
      },
    };

    /** Fallback used when no locale service is installed (degraded hosts, tests). */
    function fallbackText(key) {
      return MESSAGES.en[key] ?? key;
    }

    /**
     * The question the button puts on the clipboard.
     *
     * Fences carry code, not a file path, so the prompt asks the agent to locate
     * the code's `path:line` itself and to report a missing record honestly.
     */
    function whyQuestion(code, lang) {
      const text = typeof code === `string` ? code : ``;
      const lines = text === `` ? 0 : text.split(`\n`).length;
      const kind = typeof lang === `string` && lang.length > 0 ? `${lang} ` : ``;
      const subject = lines > 1 ? `${kind}code block (${lines} lines)` : `${kind}line`;
      const body = text === `` ? `` : `\n\n\`\`\`\n${text}\n\`\`\`\n`;
      return (
        `Why is this ${subject} written this way?${body}\n`
        + `Use the codegraph_why tool to find the decision record for this code `
        + `(locate its path:line in the repository first if needed). `
        + `Show the decision card; if the project recorded no rationale, say so instead of guessing.`
      );
    }

    /**
     * Wrap a rendered code fence with a small copy-the-question button.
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
      const { code, lang, streaming, children, t } = props;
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
          try {
            if (!navigator.clipboard || typeof navigator.clipboard.writeText !== `function`) {
              throw new Error(`clipboard unavailable`);
            }
            await navigator.clipboard.writeText(whyQuestion(code, lang));
            setNotice(tr(`why.copied`));
          } catch {
            setNotice(tr(`why.failed`));
          }
          if (timer.current !== null) clearTimeout(timer.current);
          timer.current = setTimeout(() => {
            timer.current = null;
            setNotice(null);
          }, 4000);
        },
        [code, lang, tr],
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

      ctx.slots.inject(SLOT, () => {
        try {
          return ctx.slots.register(
            {
              name: SLOT,
              id: `codegraph.why-fence`,
              order: 1000,
              ...(hasLocale ? { locale: NS } : {}),
            },
            CodeFenceLayer,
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
