//#region ../extensions-src/react-shim.js
var e = globalThis.__storyExtensionRuntime?.React;
if (!e) throw Error("拓展界面尚未连接宿主 React runtime。");
var { Children: t, Component: n, Fragment: r, PureComponent: i, StrictMode: a, Suspense: o, cloneElement: s, createContext: c, createElement: l, createRef: u, forwardRef: d, isValidElement: f, lazy: p, memo: m, startTransition: h, use: g, useActionState: _, useCallback: v, useContext: y, useDebugValue: b, useDeferredValue: x, useEffect: S, useEffectEvent: C, useId: w, useImperativeHandle: T, useInsertionEffect: E, useLayoutEffect: D, useMemo: O, useOptimistic: k, useReducer: A, useRef: j, useState: M, useSyncExternalStore: N, useTransition: P, version: F } = e;
function I(t, n, r) {
	return e.createElement(t, r === void 0 ? n : {
		...n,
		key: r
	});
}
//#endregion
//#region src/sillytavern-controller.js
var L = (e) => {
	if (!e || e.ok === !1) throw Object.assign(Error(e?.error?.detail || e?.detail || "本次操作未完成。"), {
		code: e?.error?.code || e?.error || "ST_RESULT_UNKNOWN",
		registered: e?.error?.registered,
		model_sent: e?.error?.model_sent
	});
	return e;
}, R = (e) => JSON.parse(JSON.stringify(e)), z = (e) => e ? JSON.stringify([
	e.theater_id,
	e.branch_id,
	e.session_id
]) : "", B = (e) => e ? JSON.stringify([e.theater_id, e.branch_id]) : "", V = /* @__PURE__ */ new Set([
	"ST_MODEL_OVERRIDE_INVALID",
	"MODEL_OVERRIDE_NOT_FOUND",
	"MODEL_OVERRIDE_INVALID",
	"MODEL_OVERRIDE_UNSUPPORTED",
	"MODEL_OVERRIDE_MODEL_REQUIRED",
	"ST_DIRECTOR_NOT_CONFIGURED",
	"ST_NATIVE_PROVIDER_UNSUPPORTED",
	"ST_INPUT_REQUIRED",
	"ST_MEMORY_BUSY",
	"ST_JOB_RUNNING",
	"ST_SERVICE_CLOSING",
	"ST_REVISION_CONFLICT",
	"ST_STALE_SESSION",
	"ST_BRANCH_NOT_FOUND",
	"ST_SCOPE_REQUIRED",
	"ST_MODEL_SETTINGS_PENDING",
	"ST_REQUEST_ID_CONFLICT"
]), H = /* @__PURE__ */ new Set([
	"MODEL_OVERRIDE_NOT_FOUND",
	"MODEL_OVERRIDE_MODEL_REQUIRED",
	"ST_MODEL_OVERRIDE_INVALID"
]), U = (e) => [
	"queued",
	"running",
	"pending",
	"accepted",
	"save_pending"
].includes(e?.status), ee = "sillytavern-extension/1", W = 60, te = 32e3, ne = 3e4, G = /* @__PURE__ */ new Set([
	"off",
	"bilingual",
	"zh_only"
]), K = (e) => G.has(e) ? e : "off";
function re(e) {
	if (e.length <= te) return [e];
	let t = [], n = 0;
	for (; n < e.length;) {
		if (e.length - n <= te) {
			t.push(e.slice(n));
			break;
		}
		let r = n + ne, i = e.slice(n, r), a = Math.max(i.lastIndexOf("\n"), i.lastIndexOf(". "), i.lastIndexOf("! "), i.lastIndexOf("? "));
		a < Math.floor(ne * .5) && (a = i.lastIndexOf(" "));
		let o = a >= Math.floor(ne * .5) ? n + a + 1 : r;
		t.push(e.slice(n, o)), n = o;
	}
	return t.filter(Boolean);
}
var ie = (e, t) => `${e}:${t ?? ""}`, ae = (e, t = null) => {
	if (!e || e === "default") return null;
	if (typeof e == "string") {
		let n = (Array.isArray(t?.options) ? t.options : []).find((t) => t?.option_id === e);
		if (n?.provider_id) return {
			provider_id: String(n.provider_id),
			model: n.model ? String(n.model) : null
		};
		let r = e.indexOf("::");
		if (r > 0) {
			let t = e.slice(0, r).trim(), n = e.slice(r + 2).trim();
			return t ? {
				provider_id: t,
				model: n || null
			} : null;
		}
		return null;
	}
	if (typeof e == "object") {
		if (e.option_id === "default") return null;
		let t = typeof e.provider_id == "string" ? e.provider_id.trim() : "";
		return t ? {
			provider_id: t,
			model: typeof e.model == "string" && e.model.trim() ? e.model.trim() : null
		} : null;
	}
	return null;
}, oe = (e, t = null) => {
	let n = e || t;
	if (!n || typeof n != "object") return null;
	let r = n.active_tool === void 0 ? t?.active_tool ?? null : n.active_tool, i = Array.isArray(n.tool_traces) ? n.tool_traces : Array.isArray(t?.tool_traces) ? t.tool_traces : [];
	return {
		...n,
		active_tool: r ?? null,
		tool_traces: i
	};
}, se = class {
	constructor(e, t = {}) {
		this.api = e?.sillytavern || e, this.storage = t.storage === void 0 ? globalThis.localStorage : t.storage, this.makeId = t.makeId || (() => "st-" + crypto.randomUUID()), this.schedule = t.setTimeout || ((...e) => globalThis.setTimeout(...e)), this.unschedule = t.clearTimeout || ((e) => globalThis.clearTimeout(e)), this.listeners = /* @__PURE__ */ new Set(), this.generation = 0, this.sourceSequence = 0, this.catalogSequence = 0, this.previewSequence = 0, this.originalSequence = 0, this.applySequence = 0, this.directorySequences = /* @__PURE__ */ new Map(), this.requestDetailSequence = 0, this.requestHistorySequence = 0, this.translationSequence = 0, this.inFlightTranslations = /* @__PURE__ */ new Set(), this.translationScopeTheaterId = null, this.translationCacheScope = null, this.snapshot = {
			catalog: null,
			view: null,
			loading: !1,
			pending: !1,
			error: null,
			notice: "",
			preview: null,
			directory: null,
			directories: {},
			sourceLoading: !1,
			original: null,
			request: null,
			requestDetail: null,
			requestHistory: null,
			requestHistoryLoading: !1,
			requestHistoryError: null,
			attempt: null,
			lastFailedJob: null,
			applyPreview: null,
			draft: "",
			directorDraft: "",
			offset: 0,
			limit: 20,
			query: "",
			started: !1,
			importing: !1,
			importResult: null,
			stSources: null,
			outline: null,
			outlineLoading: !1,
			outlineRevision: null,
			outlineError: null,
			currentIndex: null,
			focusMessage: null,
			latestToken: 0,
			userProfile: this.readLocal("user-profile"),
			directorModelOverride: ae(this.readLocal("director-model-override")),
			worldbookDebug: null,
			worldbookDebugLoading: !1,
			worldbookDebugError: null,
			translationMode: K(this.readLocal("st.translation.mode")),
			translations: {},
			translationLoading: !1,
			translationError: null,
			translationStatus: null,
			translationEpoch: 0
		};
	}
	subscribe = (e) => (this.listeners.add(e), () => this.listeners.delete(e));
	getSnapshot = () => this.snapshot;
	publish(e) {
		this.snapshot = {
			...this.snapshot,
			...e
		};
		for (let e of this.listeners) e();
	}
	readLocal(e) {
		try {
			return JSON.parse(this.storage?.getItem(ee + ":" + e) || "null");
		} catch {
			return null;
		}
	}
	writeLocal(e, t) {
		try {
			t == null ? this.storage?.removeItem(ee + ":" + e) : this.storage?.setItem(ee + ":" + e, JSON.stringify(t));
		} catch {}
	}
	setDirectorModelOverride(e) {
		let t = ae(e, this.snapshot.catalog?.director_models);
		return this.writeLocal("director-model-override", t), this.publish({ directorModelOverride: t }), t;
	}
	saveUserProfile(e) {
		let t = {
			user_name: String(e?.user_name || "").slice(0, 200),
			persona: String(e?.persona || "").slice(0, 8e3)
		};
		this.writeLocal("user-profile", t), this.publish({ userProfile: t });
	}
	setDraft(e, t = !1) {
		let n = B(this.snapshot.view?.scope);
		if (!n) return;
		let r = {
			draft: t ? this.snapshot.draft : e,
			directorDraft: t ? e : this.snapshot.directorDraft
		};
		this.writeLocal("draft:" + n, r), this.publish(r);
	}
	moveDraftToDirector() {
		let e = B(this.snapshot.view?.scope), t = this.snapshot.draft || "", n = this.snapshot.directorDraft || "", r = {
			draft: "",
			directorDraft: n.trim() && t.trim() ? `${n.trim()}\n${t}` : t || n
		};
		e && this.writeLocal("draft:" + e, r), this.publish(r);
	}
	async start() {
		if (this.live = !0, this.disposed = !1, this.publish({
			started: !0,
			pending: !1,
			loading: !1
		}), await this.catalog(), !this.live) return;
		if (this.snapshot.view) {
			await this.refresh(), this.live && this.snapshot.translationMode !== "off" && !this.snapshot.translationStatus && this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id);
			return;
		}
		let e = this.readLocal("current");
		e?.theater_id && await this.open(e.theater_id, e.branch_id), this.live && this.snapshot.translationMode !== "off" && !this.snapshot.translationStatus && this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id);
	}
	dispose() {
		this.live = !1, this.disposed = !0, this.generation++, this.sourceSequence++, this.previewSequence++, this.translationSequence++, this.inFlightTranslations.clear(), this.unschedule(this.timer);
	}
	dismissError() {
		this.publish({ error: null });
	}
	dismissTranslationError() {
		this.snapshot.translationError && this.publish({ translationError: null });
	}
	retryTranslation() {
		this.publish({
			translationError: null,
			translationEpoch: (this.snapshot.translationEpoch || 0) + 1
		}), (this.snapshot.translationMode !== "off" || this.snapshot.translationStatus) && this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id);
	}
	setTranslationMode(e) {
		let t = K(e);
		return this.writeLocal("st.translation.mode", t), t === "off" ? (this.translationSequence++, this.inFlightTranslations.clear(), this.publish({
			translationMode: "off",
			translationLoading: !1,
			translationError: null
		}), t) : (this.publish({
			translationMode: t,
			translationError: null
		}), this.snapshot.translationStatus || this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id), t);
	}
	cycleTranslationMode() {
		let e = this.snapshot.translationMode, t = e === "off" ? "bilingual" : e === "bilingual" ? "zh_only" : "off";
		return this.setTranslationMode(t);
	}
	async loadTranslationStatus(e = this.snapshot.view?.scope?.theater_id) {
		if (!this.api?.operate) return null;
		try {
			let t = await this.api.operate({
				operation: "translation_status",
				...e ? { theater_id: e } : {}
			});
			if (this.disposed || !t || t.ok === !1) return null;
			let n = {
				configured: !!t.configured,
				key_source: t.key_source || null,
				year_month: t.year_month || "",
				used_chars: Number(t.used_chars) || 0,
				monthly_char_limit: Number.isInteger(t.monthly_char_limit) ? t.monthly_char_limit : 45e4,
				global_glossary: Array.isArray(t.global_glossary) ? t.global_glossary : [],
				theater_glossary: Array.isArray(t.theater_glossary) ? t.theater_glossary : []
			};
			return this.publish({ translationStatus: n }), n;
		} catch {
			return null;
		}
	}
	async saveTranslationGlossary(e, t, n = this.snapshot.view?.scope?.theater_id) {
		if (!this.api?.operate) return null;
		let r = e === "theater" ? "theater" : "global", i = (Array.isArray(t) ? t : []).map((e) => ({
			source: String(e?.source ?? "").trim(),
			target: String(e?.target ?? "").trim()
		})).filter((e) => e.source.length > 0), a = L(await this.api.operate({
			operation: "translation_glossary_save",
			glossary_scope: r,
			...n ? { theater_id: n } : {},
			entries: i
		}));
		if (this.disposed) return a;
		let o = this.snapshot.translationStatus || {}, s = {
			configured: a.configured === void 0 ? !!o.configured : !!a.configured,
			key_source: a.key_source === void 0 ? o.key_source || null : a.key_source,
			year_month: a.year_month || o.year_month || "",
			used_chars: a.used_chars === void 0 ? o.used_chars || 0 : Number(a.used_chars) || 0,
			monthly_char_limit: Number.isInteger(a.monthly_char_limit) ? a.monthly_char_limit : Number.isInteger(o.monthly_char_limit) ? o.monthly_char_limit : 45e4,
			global_glossary: Array.isArray(a.global_glossary) ? a.global_glossary : r === "global" ? i : o.global_glossary || [],
			theater_glossary: Array.isArray(a.theater_glossary) ? a.theater_glossary : r === "theater" ? i : o.theater_glossary || []
		};
		return this.translationSequence++, this.inFlightTranslations.clear(), this.publish({
			translationStatus: s,
			translations: {},
			translationLoading: !1,
			translationError: null,
			translationEpoch: (this.snapshot.translationEpoch || 0) + 1
		}), a;
	}
	async requestParagraphTranslations(e, t = this.snapshot.view?.scope?.theater_id) {
		if (!this.api?.operate || !Array.isArray(e) || this.snapshot.translationMode === "off") return null;
		let n = t || "__global__";
		this.translationCacheScope !== null && this.translationCacheScope !== n ? (this.translationSequence++, this.inFlightTranslations.clear(), this.translationCacheScope = n, this.publish({
			translations: {},
			translationLoading: !1
		})) : this.translationCacheScope === null && (this.translationCacheScope = n);
		let r = `${n}::`, i = this.snapshot.translations || {}, a = /* @__PURE__ */ new Set(), o = [], s = !1;
		for (let t of e) {
			let e = typeof t == "string" ? t.trim() : "";
			e && !a.has(e) && (a.add(e), /[A-Za-z]/.test(e) && (Object.hasOwn(i, e) ? typeof i[e] == "string" && i[e].trim() && (s = !0) : this.inFlightTranslations.has(r + e) || o.push(e)));
		}
		if (!o.length) return s && this.snapshot.translationError && this.inFlightTranslations.size === 0 && this.publish({ translationError: null }), this.snapshot.translations;
		let c = this.translationSequence;
		for (let e of o) this.inFlightTranslations.add(r + e);
		this.publish({ translationLoading: !0 });
		let l = [], u = /* @__PURE__ */ new Map();
		for (let e of o) {
			let t = re(e);
			t.length > 1 && u.set(e, Array(t.length)), t.forEach((n, r) => {
				l.push({
					origText: e,
					partIndex: r,
					partCount: t.length,
					text: n
				});
			});
		}
		try {
			for (let e = 0; e < l.length && !(this.disposed || c !== this.translationSequence || this.translationCacheScope !== n || this.snapshot.translationMode === "off"); e += W) {
				let r = l.slice(e, e + W), i = r.map((e, t) => ({
					id: `p${t}`,
					text: e.text
				})), a;
				try {
					a = await this.api.operate({
						operation: "translate_paragraphs",
						...t ? { theater_id: t } : {},
						target_lang: "zh-CN",
						items: i
					});
				} catch (e) {
					!this.disposed && c === this.translationSequence && this.publish({ translationError: {
						code: e?.code || "ST_TRANSLATION_FAILED",
						detail: e?.message || "翻译请求暂未完成。"
					} });
					break;
				}
				if (this.disposed || c !== this.translationSequence || this.translationCacheScope !== n || this.snapshot.translationMode === "off") break;
				if (!a || a.ok === !1) {
					this.publish({ translationError: {
						code: a?.error?.code || a?.code || "ST_TRANSLATION_FAILED",
						detail: a?.error?.detail || a?.detail || "翻译暂不可用。"
					} });
					break;
				}
				let o = { ...this.snapshot.translations || {} }, s = a.translations && typeof a.translations == "object" ? a.translations : {}, d = new Set(Array.isArray(a.skipped_ids) ? a.skipped_ids : []);
				r.forEach((e, t) => {
					let n = `p${t}`, r = typeof s[n] == "string", i = d.has(n);
					if (r || i) {
						if (e.partCount === 1) o[e.origText] = r ? s[n] : "";
						else {
							let t = u.get(e.origText);
							t && (t[e.partIndex] = r ? s[n] : e.text, t.every((e) => typeof e == "string") && (o[e.origText] = t.join("")));
						}
					}
				});
				let f = Number.isFinite(a.used_chars) ? { translationStatus: {
					configured: !0,
					key_source: this.snapshot.translationStatus?.key_source || null,
					global_glossary: this.snapshot.translationStatus?.global_glossary || [],
					theater_glossary: this.snapshot.translationStatus?.theater_glossary || [],
					...this.snapshot.translationStatus || {},
					used_chars: Number(a.used_chars),
					...Number.isInteger(a.monthly_char_limit) ? { monthly_char_limit: a.monthly_char_limit } : {},
					...a.year_month ? { year_month: a.year_month } : {}
				} } : {};
				this.publish({
					translations: o,
					translationError: null,
					...f
				});
			}
			return this.snapshot.translations;
		} finally {
			for (let e of o) this.inFlightTranslations.delete(r + e);
			!this.disposed && c === this.translationSequence && this.publish({ translationLoading: this.inFlightTranslations.size > 0 });
		}
	}
	dismissLastFailedJob() {
		this.publish({
			lastFailedJob: null,
			error: null
		});
	}
	clearApplyPreview() {
		this.applySequence++, this.snapshot.applyPreview && this.publish({ applyPreview: null });
	}
	async catalog() {
		if (!this.api?.catalog) return this.publish({ error: "小剧场拓展尚未连接，请检查安装状态。" }), null;
		let e = ++this.catalogSequence;
		try {
			let t = L(await this.api.catalog());
			return e === this.catalogSequence && this.publish({ catalog: t }), t;
		} catch (t) {
			return e === this.catalogSequence && this.publish({ error: t.message }), null;
		}
	}
	_acceptView(e, t, { reset: n = !1 } = {}) {
		if (t !== this.generation || !e?.scope || !n && this.snapshot.view && z(e.scope) !== z(this.snapshot.view.scope) || !n && this.snapshot.view && e.revision < this.snapshot.view.revision) return !1;
		let r = B(e.scope), i = this.readLocal("draft:" + r) || {}, a = this.readLocal("request:" + r), o = U(e.active_job) ? e.active_job : null, s = oe(e.active_job?.live_stream, e.live_stream), c = o ? {
			...a || {},
			...this.snapshot.attempt?.request_id === o.request_id ? this.snapshot.attempt : {},
			...o,
			scope: e.scope,
			...s ? { live_stream: s } : {},
			localStartedAt: this.snapshot.attempt?.request_id === o.request_id && this.snapshot.attempt?.localStartedAt || a?.localStartedAt || Date.now()
		} : null;
		c ? this.writeLocal("request:" + r, c) : a && this.writeLocal("request:" + r, null), this.writeLocal("current", {
			theater_id: e.scope.theater_id,
			branch_id: e.scope.branch_id
		});
		let l = e.scope?.theater_id || null, u = l || "__global__", d = this.translationScopeTheaterId !== null && this.translationScopeTheaterId !== l || this.translationCacheScope !== null && this.translationCacheScope !== u;
		this.translationScopeTheaterId = l, this.translationCacheScope = u, d && (this.translationSequence++, this.inFlightTranslations.clear());
		let f = n || c ? { attempt: c } : !e.active_job && this.snapshot.attempt && this.snapshot.attempt.status !== "unknown" ? { attempt: null } : {};
		this.publish({
			view: e,
			loading: !1,
			...Number.isInteger(e.offset) ? { offset: e.offset } : {},
			...Number.isInteger(e.offset) ? { currentIndex: e.offset } : {},
			...f,
			...d ? {
				translations: {},
				translationLoading: !1,
				translationEpoch: (this.snapshot.translationEpoch || 0) + 1
			} : {},
			...n ? {
				draft: i.draft || "",
				directorDraft: i.directorDraft || "",
				request: null,
				requestDetail: null,
				requestHistory: null,
				requestHistoryLoading: !1,
				requestHistoryError: null,
				lastFailedJob: null,
				applyPreview: null,
				outline: null,
				outlineRevision: null,
				outlineError: null,
				focusMessage: null
			} : {}
		}), d && this.live && this.snapshot.translationMode !== "off" && this.loadTranslationStatus(l);
		let p = o || c;
		return p?.request_id && !this.disposed && this.checkRequest(p.request_id), this.live && (n || !this.snapshot.outline || this.snapshot.outlineRevision !== e.revision) && this.loadOutline(), !0;
	}
	async create(e, t = {}) {
		let n = ++this.generation;
		this.unschedule(this.timer);
		let r = this.snapshot.view, i = t?.copy === "full" ? "full" : t?.copy === "settings" ? "settings" : "blank", a = i === "full" ? "已复制当前小剧场；原小剧场没有改动。" : i === "settings" ? "已新建小剧场并沿用当前设置；正文从空白开始。" : "小剧场已创建并保存。";
		this.publish({
			loading: !0,
			pending: !1,
			error: null,
			...r ? {} : {
				view: null,
				offset: 0,
				query: "",
				attempt: null
			}
		});
		try {
			let t = {
				operation: "create",
				title: e,
				request_id: this.makeId()
			};
			if (i !== "blank") {
				if (!r) throw Error("请先打开一个要沿用的小剧场。");
				t.copy_from = R(r.scope), t.expected_revision = r.revision, t.copy_messages = i === "full";
			}
			let o = L(await this.api.operate(t));
			this._acceptView(o, n, { reset: !0 }) && (this.publish({ notice: a }), this.catalog());
		} catch (e) {
			n === this.generation && this.publish({
				loading: !1,
				error: e.message
			});
		}
	}
	async open(e, t) {
		let n = ++this.generation;
		this.unschedule(this.timer), this.publish({
			loading: !0,
			pending: !1,
			error: null,
			view: null,
			offset: 0,
			query: "",
			attempt: null,
			request: null,
			requestDetail: null,
			requestHistory: null,
			requestHistoryLoading: !1,
			requestHistoryError: null,
			applyPreview: null
		});
		try {
			let r = L(await this.api.operate({
				operation: "open",
				theater_id: e,
				...t ? { branch_id: t } : {}
			}));
			if (this._acceptView(r, n, { reset: !0 })) {
				let e = this.readLocal("position:" + B(r.scope));
				e && (Number.isInteger(e.offset) || e.query) && await this.refresh(e);
			}
		} catch (e) {
			n === this.generation && this.publish({
				loading: !1,
				error: e.message
			});
		}
	}
	async refresh({ offset: e = this.snapshot.offset, query: t = this.snapshot.query } = {}) {
		let n = this.snapshot.view?.scope;
		if (!n || this.snapshot.loading) return;
		let r = this.generation;
		this.followResult = !1, this.publish({
			loading: !0,
			error: null
		});
		try {
			let i = L(await this.api.operate({
				operation: "view",
				scope: R(n),
				offset: e,
				limit: 20,
				query: t
			}));
			this._acceptView(i, r) ? (this.writeLocal("position:" + B(n), {
				offset: e,
				query: t
			}), this.publish({
				offset: e,
				query: t
			})) : r === this.generation && z(n) === z(this.snapshot.view?.scope) && this.publish({ loading: !1 });
		} catch (e) {
			r === this.generation && this.publish({
				loading: !1,
				error: e.message
			});
		}
	}
	async loadWorldbookDebug() {
		let e = this.snapshot.view?.scope;
		if (!e) return null;
		let t = this.generation;
		this.publish({
			worldbookDebug: null,
			worldbookDebugLoading: !0,
			worldbookDebugError: null
		});
		try {
			let n = L(await this.api.operate({
				operation: "worldbook_debug",
				scope: R(e)
			}));
			return t === this.generation ? (this.publish({
				worldbookDebug: n,
				worldbookDebugLoading: !1
			}), n) : null;
		} catch (e) {
			return t === this.generation && this.publish({
				worldbookDebugLoading: !1,
				worldbookDebugError: e.message
			}), null;
		}
	}
	async loadOutline() {
		let e = this.snapshot.view?.scope;
		if (!e) return null;
		let t = this.generation;
		this.publish({
			outlineLoading: !0,
			outlineError: null
		});
		try {
			let n = L(await this.api.operate({
				operation: "outline",
				scope: R(e)
			}));
			return t !== this.generation || z(e) !== z(this.snapshot.view?.scope) ? null : (this.publish({
				outline: Array.isArray(n.items) ? n.items : [],
				outlineRevision: Number.isInteger(n.revision) ? n.revision : null,
				outlineLoading: !1
			}), n);
		} catch (e) {
			return t === this.generation && this.publish({
				outlineLoading: !1,
				outlineError: e.message
			}), null;
		}
	}
	async sortMessages() {
		let e = this.snapshot, t = e.view;
		if (!t || e.loading || e.pending) return null;
		let n = this.generation, r = (e.outline || []).find((t) => t.index === e.currentIndex)?.message_id || null;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let i = L(await this.api.operate({
				operation: "sort_messages",
				scope: R(t.scope),
				expected_revision: t.revision,
				request_id: this.makeId(),
				offset: e.offset
			}));
			if (n !== this.generation) return i;
			if (this._acceptView(i, n), await this.loadOutline(), i.sorted && r) {
				let e = (this.snapshot.outline || []).find((e) => e.message_id === r);
				e && Number.isInteger(e.index) && await this.jumpTo(e.index);
			}
			return this.publish({
				pending: !1,
				notice: i.sorted ? "已按原始行号整理；正文没有删除。" : "已经是原始行号顺序，无需整理。"
			}), i;
		} catch (e) {
			return n === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	setCurrentIndex(e) {
		Number.isInteger(e) && e !== this.snapshot.currentIndex && this.publish({ currentIndex: e });
	}
	async jumpTo(e) {
		if (!Number.isInteger(e)) return;
		let t = (this.snapshot.outline || []).find((t) => t.index === e);
		this.publish({ focusMessage: t?.message_id || null });
		for (let e = 0; e < 40 && this.snapshot.loading; e += 1) await new Promise((e) => this.schedule(e, 100));
		this.snapshot.loading || await this.refresh({
			offset: Math.max(0, e - 2),
			query: ""
		});
	}
	clearFocus() {
		this.snapshot.focusMessage && this.publish({ focusMessage: null });
	}
	async latest() {
		let e = this.snapshot.view?.message_total || 0;
		e && (this.publish({ latestToken: (this.snapshot.latestToken || 0) + 1 }), await this.refresh({
			offset: Math.max(0, e - 20),
			query: ""
		}));
	}
	readScroll() {
		let e = B(this.snapshot.view?.scope);
		return e ? this.readLocal("scroll:" + e) : null;
	}
	writeScroll(e) {
		let t = B(this.snapshot.view?.scope);
		t && this.writeLocal("scroll:" + t, e);
	}
	async chooseFile(e, t) {
		if (this.snapshot.pending) return;
		let n = ++this.previewSequence;
		this.publish({
			sourceLoading: !0,
			error: null,
			preview: null
		});
		try {
			let r = L(await this.api.chooseFile({
				kind: e,
				...t ? { source_id: t } : {}
			}));
			if (n !== this.previewSequence) return;
			this.publish({
				sourceLoading: !1,
				...r.cancelled ? { notice: "已取消文件选择。" } : {
					preview: r,
					notice: "仅预览，原件尚未保存或采用。"
				}
			});
		} catch (e) {
			n === this.previewSequence && this.publish({
				sourceLoading: !1,
				error: e.message
			});
		}
	}
	closePreview() {
		this.snapshot.pending || (this.previewSequence++, this.publish({ preview: null }));
	}
	async savePreview() {
		let e = this.snapshot.preview;
		if (!e?.preview_id || this.snapshot.pending) return;
		let t = this.previewSequence;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let n = L(await this.api.operate({
				operation: "save",
				preview_id: e.preview_id,
				request_id: this.makeId()
			}));
			t === this.previewSequence && this.publish({
				pending: !1,
				preview: null,
				notice: n.reused ? "同版原件已复用；当前采用版本保持。" : "原件已保存，尚未采用。"
			}), this.catalog();
		} catch (e) {
			t === this.previewSequence && this.publish({
				pending: !1,
				error: e.message
			});
		}
	}
	_publishDirectory(e, t) {
		let n = Object.entries(this.snapshot.directories).filter(([t]) => t !== e);
		n.push([e, t]), this.publish({ directories: Object.fromEntries(n.slice(-24)) });
	}
	async loadDirectory(e, t, { force: n = !1 } = {}) {
		if (!e) return null;
		let r = ie(e, t), i = this.snapshot.directories[r];
		if (!n && i?.status === "ready" && i.data) return i.data;
		let a = (this.directorySequences.get(r) || 0) + 1;
		this.directorySequences.set(r, a), this._publishDirectory(r, {
			status: "loading",
			data: i?.data || null,
			error: null
		});
		try {
			let n = L(await this.api.operate({
				operation: "read",
				source_id: e,
				version: t,
				metadata_only: !0
			}));
			return this.directorySequences.get(r) === a ? (this._publishDirectory(r, {
				status: "ready",
				data: n,
				error: null
			}), n) : null;
		} catch (e) {
			return this.directorySequences.get(r) === a && (this._publishDirectory(r, {
				status: "error",
				data: null,
				error: e.message
			}), this.publish({ error: e.message })), null;
		}
	}
	async savePresetCopy({ source_id: e, base_version: t, entries: n }) {
		let r = this.snapshot;
		if (!e || r.pending) return null;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let r = L(await this.api.operate({
				operation: "preset_edit",
				source_id: e,
				base_version: t,
				entries: R(n),
				request_id: this.makeId()
			}));
			return r.source && await this.loadDirectory(r.source.source_id, r.source.version, { force: !0 }), this.publish({
				pending: !1,
				notice: `预设已另存为 v${r.version ?? r.source?.version ?? ""}；原版本保留。`
			}), this.catalog(), r;
		} catch (e) {
			return this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async directory(e, t) {
		let n = ++this.sourceSequence;
		this.publish({
			sourceLoading: !0,
			error: null,
			directory: null,
			original: null
		});
		let r = await this.loadDirectory(e, t);
		n === this.sourceSequence && this.publish({
			sourceLoading: !1,
			...r ? { directory: r } : {}
		});
	}
	async importFile(e, t, n) {
		if (this.snapshot.pending || this.snapshot.importing) return null;
		let r = ++this.previewSequence;
		this.publish({
			importing: !0,
			error: null,
			importResult: null,
			notice: ""
		});
		try {
			let i = L(await this.api.chooseFile({
				kind: e,
				...t ? { source_id: t } : {},
				...n ? { st_id: n } : {}
			}));
			if (r !== this.previewSequence) return null;
			if (i.cancelled) return this.publish({
				importing: !1,
				notice: "已取消导入。"
			}), null;
			let a = L(await this.api.operate({
				operation: "save",
				preview_id: i.preview_id,
				request_id: this.makeId()
			}));
			if (r !== this.previewSequence) return null;
			let o = a.source || null, s = {
				status: "saved",
				kind: i.kind || e,
				filename: o?.filename || "",
				source: o,
				summary: i.summary || {},
				diff: i.diff || null,
				issues: i.issues || [],
				requiresSelection: i.requires_selection === !0,
				reused: a.reused === !0,
				records: i.records || [],
				memory_pages: i.memory_pages || []
			};
			return o?.source_id && this._publishDirectory(ie(o.source_id, o.version), {
				status: "ready",
				data: {
					source: o,
					records: s.records,
					memory_pages: s.memory_pages
				},
				error: null
			}), this.publish({
				importing: !1,
				importResult: s,
				notice: a.reused ? "这份文件以前存过，已直接复用原文件。" : "文件已保存，还没用到故事里。"
			}), this.catalog(), s;
		} catch (t) {
			return r === this.previewSequence && this.publish({
				importing: !1,
				importResult: {
					status: "error",
					kind: e,
					message: t.message
				},
				error: null
			}), null;
		}
	}
	dismissImportResult() {
		this.publish({ importResult: null });
	}
	setSpeechScript(e) {
		return this.write("speech_script", { enabled: e === !0 });
	}
	async listStSources() {
		if (!this.api?.stSources) return this.publish({ stSources: {
			ok: !1,
			error: {
				code: "ST_BRIDGE",
				detail: "这个入口没有连接酒馆目录扫描。"
			},
			groups: {}
		} }), null;
		let e = await this.api.stSources();
		return this.publish({ stSources: e }), e;
	}
	async chooseStRoot() {
		if (!this.api?.stRoot) return null;
		let e = await this.api.stRoot();
		return e && !e.cancelled && this.publish({ stSources: e }), e;
	}
	async readOriginal(e, t, n, r) {
		let i = this.sourceSequence, a = ++this.originalSequence;
		try {
			let o = L(await this.api.operate({
				operation: "read",
				source_id: e,
				version: t,
				...n ? { record_id: n } : {},
				...r ? { page_id: r } : {}
			}));
			i === this.sourceSequence && a === this.originalSequence && this.publish({ original: o });
		} catch (e) {
			i === this.sourceSequence && a === this.originalSequence && this.publish({ error: e.message });
		}
	}
	closeOriginal() {
		this.originalSequence++, this.publish({ original: null });
	}
	async write(e, t = {}) {
		let n = this.snapshot, r = n.view?.scope;
		if (!r || n.loading || n.pending || n.attempt || U(n.view.active_job)) return null;
		let i = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let a = L(await this.api.operate({
				operation: e,
				scope: R(r),
				expected_revision: n.view.revision,
				request_id: this.makeId(),
				...R(t)
			}));
			return i === this.generation && (e === "branch" ? (this.generation++, this._acceptView(a, this.generation, { reset: !0 })) : this._acceptView(a, i), this.publish({
				pending: !1,
				applyPreview: null,
				notice: "本小剧场已保存；后续请求采用当前设置。"
			}), this.catalog()), a;
		} catch (e) {
			return i === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async branchAt(e) {
		let t = this.snapshot, n = t.view;
		if (!n || !e || t.loading || t.pending || t.attempt || U(n.active_job)) return null;
		let r = (t.outline || []).find((t) => t.message_id === e), i = r && Number.isInteger(r.index) ? `从第 ${r.index + 1} 条分支` : "从这条消息分支", a = await this.write("branch", {
			title: i,
			through_message_id: e
		});
		return a && this.publish({ notice: "已从这条消息另开分支；原分支和后面的正文都还在。" }), a;
	}
	async deleteBranch() {
		let e = this.snapshot, t = e.view;
		if (!t || e.loading || e.pending || e.attempt || U(t.active_job) || (t.branches || []).length <= 1) return null;
		let n = this.generation, r = R(t.scope), i = B(r);
		this.unschedule(this.timer), this.publish({
			pending: !0,
			error: null
		});
		try {
			let e = L(await this.api.operate({
				operation: "delete_branch",
				scope: r,
				expected_revision: t.revision,
				request_id: this.makeId()
			}));
			if (n !== this.generation) return e;
			this.writeLocal("draft:" + i, null), this.writeLocal("position:" + i, null), this.writeLocal("request:" + i, null);
			let a = ++this.generation;
			return this._acceptView(e, a, { reset: !0 }) ? (this.publish({
				pending: !1,
				notice: `已删除分支「${e.deleted_branch_title || t.branch_title || "原分支"}」；已切到「${e.branch_title || "其他分支"}」。`
			}), this.catalog(), e) : (this.publish({
				pending: !1,
				error: "分支已删除，但页面没有切过去；请重新打开另一个分支。"
			}), e);
		} catch (e) {
			return n === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async reroll(e) {
		let t = this.snapshot, n = t.view;
		if (!n || !e || t.loading || t.pending || t.attempt || U(n.active_job)) return null;
		let r = this.generation, i = this.makeId(), a = R(n.scope), o = {
			operation: "reroll",
			scope: a,
			expected_revision: n.revision,
			request_id: i,
			reply_message_id: e
		}, s = /* @__PURE__ */ new Set([
			"ST_REVISION_CONFLICT",
			"ST_JOB_RUNNING",
			"ST_REROLL_NOT_AVAILABLE",
			"ST_MODEL_SETTINGS_PENDING",
			"ST_SERVICE_CLOSING",
			"ST_OPERATION_NOT_ALLOWED",
			"ST_REQUEST_ID_CONFLICT"
		]);
		this.followResult = !0, this.publish({
			pending: !0,
			error: null,
			notice: "正在另存旧版并生成新回复…"
		});
		try {
			let e;
			try {
				e = L(await this.api.operate(o));
			} catch (t) {
				if (s.has(t.code)) throw t;
				e = L(await this.api.operate(o));
			}
			let t = e.job || e.active_job || {
				request_id: i,
				operation: "reroll",
				status: "queued",
				scope: e.scope || a
			};
			this.writeLocal("request:" + B(e.scope), {
				...t,
				scope: e.scope
			});
			let n = ++this.generation;
			return this._acceptView(e, n, { reset: !0 }) ? (this.publish({
				pending: !1,
				notice: "旧版已留在原分支；正在生成新版本。"
			}), this.catalog(), this.checkRequest(t.request_id || i), e) : (this.publish({
				pending: !1,
				error: "新分支已经保存，但页面没有切换过来；请刷新后查看分支列表。"
			}), e);
		} catch (e) {
			return this.followResult = !1, r === this.generation && this.publish({
				pending: !1,
				error: e.message,
				notice: "本次重 Roll 尚未确认；请查看分支列表，原分支和旧回复都还在。"
			}), null;
		}
	}
	async previewArrangement(e, t = null) {
		let n = this.snapshot;
		if (!n.view || n.pending) return null;
		let r = this.generation, i = ++this.applySequence;
		this.publish({
			pending: !0,
			error: null,
			applyPreview: null
		});
		try {
			let a = L(await this.api.operate({
				operation: t ? "adopt_arrangement" : "apply",
				scope: R(n.view.scope),
				expected_revision: n.view.revision,
				request_id: this.makeId(),
				...t ? { director_request_id: t } : { arrangement: R(e) },
				preview_only: !0
			}));
			if (r === this.generation && i !== this.applySequence) return this.publish({ pending: !1 }), null;
			if (r !== this.generation) return null;
			let o = {
				response: a.preview,
				operation: t ? "adopt_arrangement" : "apply",
				arrangement: R(e),
				director_request_id: t,
				revision: n.view.revision,
				scopeKey: z(n.view.scope)
			};
			return this.publish({
				pending: !1,
				applyPreview: o
			}), o;
		} catch (e) {
			return r === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async adoptArrangement(e) {
		let t = this.snapshot;
		if (!t.view || t.loading || t.pending) return { status: "blocked" };
		let n = await this.previewArrangement(e);
		if (!n) return { status: "failed" };
		let r = (n.response?.unsupported || []).filter((e) => e.severity !== "info");
		return r.length ? {
			status: "needs-acknowledgement",
			unsupported: r
		} : await this.applyArrangement([]) ? { status: "applied" } : { status: "failed" };
	}
	async previewSelection(e) {
		let t = this.snapshot;
		if (!t.view || t.pending) return null;
		let n = this.generation, r = ++this.applySequence;
		this.publish({
			pending: !0,
			error: null,
			applyPreview: null
		});
		try {
			let i = L(await this.api.operate({
				operation: "adopt",
				scope: R(t.view.scope),
				expected_revision: t.view.revision,
				request_id: this.makeId(),
				selection: R(e),
				preview_only: !0
			}));
			if (n === this.generation && r !== this.applySequence) return this.publish({ pending: !1 }), null;
			if (n !== this.generation) return null;
			let a = {
				response: i.preview,
				operation: "adopt",
				selection: R(e),
				selectionKey: JSON.stringify(e),
				revision: t.view.revision,
				scopeKey: z(t.view.scope)
			};
			return this.publish({
				pending: !1,
				applyPreview: a
			}), a;
		} catch (e) {
			return n === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async adoptSelection(e) {
		let t = this.snapshot;
		if (!t.view || t.loading || t.pending || t.attempt || U(t.view.active_job)) return t.view && (t.attempt || U(t.view.active_job)) && this.publish({ error: "当前有生成或请求正在进行，请等待完成后再保存。" }), { status: "blocked" };
		let n = new Set((t.view.warnings || []).filter((e) => e && e.severity !== "info" && e.code).map((e) => e.code)), r = await this.previewSelection(e);
		if (!r) return this.snapshot.error || this.publish({ error: "保存预览在发送前已被新操作打断，请再试一次。" }), { status: "failed" };
		let i = (r.response?.unsupported || []).filter((e) => e && e.severity !== "info"), a = i.some((e) => !e.code), o = [...new Set(i.map((e) => e.code).filter(Boolean))], s = o.filter((e) => !n.has(e));
		return !a && s.length === 0 ? await this.applyArrangement(o) ? (o.length > 0 && this.publish({ notice: `本小剧场已保存；沿用已确认的 ${o.length} 类提醒。` }), { status: "applied" }) : { status: "failed" } : {
			status: "needs-acknowledgement",
			unsupported: i
		};
	}
	async applyArrangement(e = []) {
		let t = this.snapshot.applyPreview, n = this.snapshot.view;
		if (!t || !n || t.revision !== n.revision || t.scopeKey !== z(n.scope)) this.publish({
			error: "本小剧场已有变化，请重新预览编排。",
			applyPreview: null
		});
		else return this.write(t.operation || "apply", {
			...t.director_request_id ? { director_request_id: t.director_request_id } : t.operation === "adopt" ? { selection: t.selection } : { arrangement: t.arrangement },
			acknowledged_unsupported: e
		});
	}
	async submit(e = !1) {
		let t = this.snapshot, n = t.view, r = e ? t.directorDraft : t.draft;
		if (!n || !r.trim() || t.pending || t.attempt || U(n.active_job)) return;
		let i = this.generation, a = this.makeId(), o = R(n.scope), s = e ? ae(t.directorModelOverride, t.catalog?.director_models) : null;
		this.followResult = !e;
		let c = {
			request_id: a,
			scope: o,
			operation: e ? "discuss" : "send",
			status: "unknown",
			localStartedAt: Date.now()
		};
		this.writeLocal("request:" + B(o), c), this.publish({
			pending: !0,
			attempt: c,
			error: null,
			lastFailedJob: null,
			request: null,
			requestDetail: null
		});
		try {
			let t = L(await this.api.operate({
				operation: c.operation,
				scope: o,
				expected_revision: n.revision,
				request_id: a,
				text: r,
				...s ? { model_override: R(s) } : {}
			}));
			if (i !== this.generation || z(o) !== z(this.snapshot.view?.scope)) return;
			let l = {
				...c,
				...t.job,
				localStartedAt: c.localStartedAt
			};
			this.writeLocal("request:" + B(o), l), (e ? this.snapshot.directorDraft : this.snapshot.draft) === r && this.setDraft("", e);
			let u = this.snapshot.view, d = {
				...u,
				revision: t.revision ?? u.revision,
				active_job: l
			};
			if (e) {
				let e = Array.isArray(u.director_messages) ? u.director_messages : [], n = t.user_message_id || t.message?.message_id || `optimistic-dir-${a}`;
				e.some((e) => e.message_id && e.message_id === n || e.request_id && e.request_id === a && e.role === "user") || (d.director_messages = [...e, {
					message_id: n,
					role: "user",
					text: r,
					request_id: a,
					optimistic: !0,
					...t.message || {}
				}]);
			} else {
				let e = Array.isArray(u.messages) ? u.messages : [], n = t.user_message_id || t.message?.message_id || `optimistic-msg-${a}`;
				e.some((e) => e.message_id && e.message_id === n || e.request_id && e.request_id === a && e.role === "user") || (d.messages = [...e, {
					message_id: n,
					role: "user",
					origin: "user",
					name: u.selection?.mapping?.user_name || void 0,
					text: r,
					request_id: a,
					optimistic: !0,
					...t.message || {}
				}], Number.isInteger(u.message_total) && (d.message_total = u.message_total + 1));
			}
			this.publish({
				pending: !1,
				attempt: l,
				view: d,
				...e ? {} : { latestToken: (this.snapshot.latestToken || 0) + 1 },
				notice: "已登记本次请求，正在等待真实结果。"
			}), this.checkRequest(a);
		} catch (t) {
			if (i === this.generation) {
				if (t.registered === !1 && t.model_sent === !1 || V.has(t.code)) {
					this.writeLocal("request:" + B(o), null);
					let n = e && H.has(t.code) ? (this.writeLocal("director-model-override", null), { directorModelOverride: null }) : {};
					this.publish({
						pending: !1,
						attempt: null,
						error: t.message,
						...n,
						notice: "输入尚未登记，没有调用模型；草稿保留，可稍后重新发送。"
					});
				} else this.publish({
					pending: !1,
					error: t.message,
					notice: "本次结果尚未确认；请查询原请求，草稿仍保留。"
				});
			}
		}
	}
	async setMemoryInterval(e) {
		let t = this.snapshot, n = t.view;
		if (!n || t.loading || t.pending) return null;
		let r = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let t = L(await this.api.operate({
				operation: "memory_config",
				scope: R(n.scope),
				request_id: this.makeId(),
				expected_revision: n.revision,
				interval: e
			}));
			return this._acceptView(t, r) && this.publish({
				pending: !1,
				notice: `记忆整理间隔改为每 ${e} 条正文。`
			}), t;
		} catch (e) {
			return r === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async editMemoryPage(e, t, n) {
		let r = this.snapshot, i = r.view;
		if (!i || r.loading || r.pending) return null;
		let a = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let r = L(await this.api.operate({
				operation: "memory_edit",
				scope: R(i.scope),
				request_id: this.makeId(),
				expected_revision: i.revision,
				page_id: e,
				title: t,
				text: n
			}));
			return this._acceptView(r, a) && this.publish({
				pending: !1,
				notice: "记忆页已保存。"
			}), r;
		} catch (e) {
			return a === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async deleteMemoryPage(e) {
		let t = this.snapshot, n = t.view;
		if (!n || t.loading || t.pending) return null;
		let r = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let t = L(await this.api.operate({
				operation: "memory_delete",
				scope: R(n.scope),
				request_id: this.makeId(),
				expected_revision: n.revision,
				page_id: e
			}));
			return this._acceptView(t, r) && this.publish({
				pending: !1,
				notice: "记忆页已删除；向量索引已同步。"
			}), t;
		} catch (e) {
			return r === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async rebuildMemory() {
		let e = this.snapshot, t = e.view;
		if (!t || e.loading || e.pending) return null;
		let n = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let e = L(await this.api.operate({
				operation: "memory_rebuild",
				scope: R(t.scope),
				request_id: this.makeId(),
				expected_revision: t.revision,
				offset: this.snapshot.offset,
				limit: 20
			}));
			return this._acceptView(e, n) && this.publish({
				pending: !1,
				notice: "正在从头整理记忆；会分页调用记忆模型。"
			}), e;
		} catch (e) {
			return n === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async extractMemory() {
		let e = this.snapshot, t = e.view;
		if (!t || e.loading || e.pending) return null;
		let n = this.generation, r = this.makeId();
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let e = L(await this.api.operate({
				operation: "memory_extract",
				scope: R(t.scope),
				expected_revision: t.revision,
				request_id: r,
				offset: this.snapshot.offset,
				limit: 20
			}));
			return this._acceptView(e, n) && this.publish({
				pending: !1,
				notice: "正在整理最近一段记忆；完成后点刷新状态。"
			}), e;
		} catch (e) {
			return n === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async acceptPartial(e) {
		let t = this.snapshot, n = t.view;
		if (!n || t.loading || t.pending || !e) return null;
		let r = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let t = L(await this.api.operate({
				operation: "accept_partial",
				scope: R(n.scope),
				request_id: e,
				offset: this.snapshot.offset,
				limit: 20
			}));
			return r === this.generation && (t?.scope ? this._acceptView(t, r) : await this.refresh(), this.publish({
				pending: !1,
				lastFailedJob: null,
				notice: "已把这次收到的部分回复保存为未完成正文。"
			}), this.live && this.checkRequest(e, {
				detail: !0,
				suppressFailure: !0
			})), t;
		} catch (e) {
			return r === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async cancelRequest(e = this.snapshot.attempt?.request_id || this.snapshot.view?.active_job?.request_id) {
		let t = this.snapshot.view;
		if (!t || !e) return null;
		let n = this.generation;
		this.publish({
			error: null,
			notice: "正在请求停止生成…"
		});
		try {
			let r = L(await this.api.operate({
				operation: "cancel_request",
				scope: R(t.scope),
				request_id: e
			}));
			if (n !== this.generation) return r;
			let i = r?.job || null;
			if (i && !U(i)) {
				if (["succeeded", "completed"].includes(i.status) || r.cancelled === !1) return this.publish({ notice: "生成已在停止前完成，正在载入结果…" }), this.live && this.checkRequest(e), r;
				let n = i.operation || this.snapshot.attempt?.operation || "send", a = n !== "discuss", o = B(t.scope), s = this.snapshot.attempt?.request_id === e && this.snapshot.attempt?.live_stream?.char_count || 0, c = a ? Math.max(Number(r.partial_char_count ?? i.partial_char_count ?? r.live_stream?.char_count ?? i.live_stream?.char_count ?? 0) || 0, s) : 0, l = a && !!(r.partial || i.partial || c > 0), u = i.error?.detail || (l ? `生成已停止，已收到 ${c} 字局部正文。` : "生成已停止。");
				this.writeLocal("request:" + o, null), this.publish({
					attempt: null,
					view: {
						...this.snapshot.view,
						revision: r.revision ?? this.snapshot.view.revision,
						active_job: null
					},
					lastFailedJob: {
						request_id: e,
						operation: n,
						status: i.status,
						error: i.error || null,
						errorMessage: u,
						partial: l,
						has_partial: l,
						partial_char_count: c,
						live_stream: r.live_stream || i.live_stream || this.snapshot.attempt?.live_stream || null,
						hint: l ? `已生成 ${c} 字局部正文，可点击「保留已生成的正文」或重试。` : "原输入已保留，可点击「重试」。"
					},
					error: u,
					notice: "生成已停止。"
				});
			} else this.live && this.checkRequest(e);
			return r;
		} catch (r) {
			return n === this.generation && (r.code === "ST_REQUEST_NOT_FOUND" && this.snapshot.attempt?.request_id === e ? (this.writeLocal("request:" + B(t.scope), null), this.publish({
				attempt: null,
				error: r.message,
				notice: "原请求未登记，已取消等待；草稿保留，可重新发送。"
			})) : this.publish({ error: r.message })), null;
		}
	}
	async adoptDirectorCandidate(e, { persistDefaults: t = !1 } = {}) {
		let n = this.snapshot, r = n.view;
		if (!r || !e || n.loading || n.pending || n.attempt || U(r.active_job)) return null;
		let i = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let n = L(await this.api.operate({
				operation: "adopt_arrangement",
				scope: R(r.scope),
				expected_revision: r.revision,
				request_id: this.makeId(),
				director_request_id: e,
				acknowledge_all: !0,
				persist_defaults: !!t
			}));
			return i === this.generation && (n?.scope ? this._acceptView(n, i) : n?.view?.scope ? this._acceptView(n.view, i) : await this.refresh(), this.publish({
				pending: !1,
				applyPreview: null,
				notice: t ? "已将导演建议应用到本剧场，并存为全局默认。" : "已将导演建议应用到本剧场。"
			}), this.api?.catalog && this.catalog()), n;
		} catch (e) {
			return i === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async saveSourceDefaults(e = {}) {
		let t = this.snapshot;
		if (!e?.source_id || t.pending) return null;
		let n = this.generation;
		this.publish({
			pending: !0,
			error: null
		});
		try {
			let r = L(await this.api.operate({
				operation: "save_source_defaults",
				...t.view?.scope ? { scope: R(t.view.scope) } : {},
				request_id: this.makeId(),
				...R(e)
			}));
			return n === this.generation && (this.publish({
				pending: !1,
				notice: "已存为该资料的全局默认设置。"
			}), this.api?.catalog && this.catalog()), r;
		} catch (e) {
			return n === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async retryUnsent(e) {
		let t = this.snapshot, n = t.view;
		if (!n || !e || t.loading || t.pending) return null;
		let r = this.generation, i = this.makeId(), a = t.lastFailedJob?.operation || "send";
		this.followResult = a !== "discuss", this.publish({
			pending: !0,
			error: null
		});
		try {
			let t = L(await this.api.operate({
				operation: "retry_unsent",
				scope: R(n.scope),
				expected_revision: n.revision,
				request_id: i,
				source_request_id: e
			}));
			if (r !== this.generation) return t;
			let o = {
				request_id: t.job?.request_id || e,
				operation: t.job?.operation || a,
				status: t.job?.status || "queued",
				scope: R(n.scope),
				localStartedAt: Date.now(),
				...t.job || {}
			};
			return this.writeLocal("request:" + B(n.scope), o), this.publish({
				pending: !1,
				lastFailedJob: null,
				attempt: o,
				view: {
					...this.snapshot.view,
					active_job: o
				},
				notice: "已重新排队；这次不会新增一条输入。"
			}), this.checkRequest(o.request_id), t;
		} catch (e) {
			return r === this.generation && this.publish({
				pending: !1,
				error: e.message
			}), null;
		}
	}
	async loadRequestHistory(e = 0) {
		let t = this.snapshot.view;
		if (!t) return null;
		let n = this.generation, r = B(t.scope), i = ++this.requestHistorySequence;
		this.publish({
			requestHistoryLoading: !0,
			requestHistoryError: null
		});
		try {
			let a = L(await this.api.operate({
				operation: "requests",
				scope: R(t.scope),
				offset: e,
				limit: 20
			}));
			return n !== this.generation || i !== this.requestHistorySequence || r !== B(this.snapshot.view?.scope) ? null : (this.publish({
				requestHistory: a,
				requestHistoryLoading: !1
			}), a);
		} catch (e) {
			return n === this.generation && i === this.requestHistorySequence && this.publish({
				requestHistoryLoading: !1,
				requestHistoryError: e.message
			}), null;
		}
	}
	async loadRequestDetails(e) {
		let t = this.snapshot.view;
		if (!t || !e) return null;
		let n = this.generation, r = B(t.scope), i = ++this.requestDetailSequence;
		this.snapshot.requestDetail?.job?.request_id !== e && this.publish({ requestDetail: null });
		try {
			let a = L(await this.api.operate({
				operation: "request",
				scope: R(t.scope),
				request_id: e
			}));
			return n !== this.generation || i !== this.requestDetailSequence || r !== B(this.snapshot.view?.scope) || r !== B(a.scope) ? null : (this.publish({ requestDetail: a }), a);
		} catch (e) {
			return n === this.generation && r === B(this.snapshot.view?.scope) && this.publish({ error: e.message }), null;
		}
	}
	async checkRequest(e = this.snapshot.attempt?.request_id, { detail: t = !1, suppressFailure: n = !1 } = {}) {
		let r = this.snapshot.view;
		if (!r || !e) return;
		this.unschedule(this.timer);
		let i = this.generation, a = B(r.scope);
		try {
			let o = L(await this.api.operate({
				operation: "request",
				scope: R(r.scope),
				request_id: e,
				summary_only: !0
			}));
			if (i !== this.generation || a !== B(this.snapshot.view?.scope) || o.scope && a !== B(o.scope)) return;
			let s = o.job || {}, c = U(s), l = oe(o.live_stream, s.live_stream), u = this.snapshot.attempt?.request_id || this.snapshot.view.active_job?.request_id, d = !u || u === e, f = this.snapshot.attempt?.request_id === e && this.snapshot.attempt?.live_stream?.char_count || 0, p = c ? {
				...this.snapshot.attempt?.request_id === e ? this.snapshot.attempt : {},
				...s,
				scope: r.scope,
				...l ? { live_stream: l } : {},
				localStartedAt: this.snapshot.attempt?.request_id === e && this.snapshot.attempt?.localStartedAt || Date.now()
			} : null, m = !c && [
				"failed",
				"interrupted",
				"cancelled"
			].includes(s.status), h = {};
			if (d && m && !n && !s.partial_accepted && !o.partial_accepted) {
				let t = s.operation || this.snapshot.attempt?.operation || "send", n = t !== "discuss", r = typeof o.result?.raw_text == "string" ? o.result.raw_text : "", i = n ? Math.max(Number(o.partial_char_count ?? s.partial_char_count ?? 0) || 0, Number(l?.char_count ?? 0) || 0, r.trim().length, f) : 0, a = n && !!(o.partial || s.partial || o.has_partial || s.has_partial || i > 0), c = s.error || o.error || null, u = c?.detail === "RemoteProtocolError" ? "模型连接被远端提前断开，没有收到完整回复。" : c?.detail || c?.message || (s.status === "interrupted" || s.status === "cancelled" ? a ? `生成已停止，已收到 ${i} 字局部正文。` : "生成已停止。" : "本次生成没有完成。"), d = a ? `已生成 ${i} 字局部正文，可点击「保留已生成的正文」或重试。` : "输入内容仍保留在分支里，可点击「重试」。";
				h = {
					lastFailedJob: {
						request_id: e,
						operation: t,
						status: s.status,
						error: c,
						errorMessage: u,
						partial: a,
						has_partial: a,
						partial_char_count: i,
						live_stream: l || (f ? this.snapshot.attempt?.live_stream : null) || null,
						hint: d,
						recovery_hint: d
					},
					error: u
				};
			}
			if (this.publish({
				request: o,
				...d ? { attempt: p } : {},
				...h,
				...s.status === "save_pending" ? { notice: o.persistence?.detail || "模型回复已收到，尚未保存；查询会重试保存，请先保持程序打开。" } : {}
			}), (t || !c && this.snapshot.requestDetail?.job?.request_id === e && this.snapshot.requestDetail.job.status !== s.status) && this.loadRequestDetails(e), d && this.writeLocal("request:" + a, p), c && this.live) this.timer = this.schedule(() => {
				this.checkRequest(e);
			}, 800);
			else if (!c) {
				let e = L(await this.api.operate({
					operation: "view",
					scope: R(r.scope),
					offset: this.snapshot.offset,
					limit: 20,
					query: this.snapshot.query
				})), t = null, n = ["send", "reroll"].includes(s.operation) || ["send", "reroll"].includes(this.snapshot.attempt?.operation);
				this.followResult && n && ["succeeded", "completed"].includes(s.status) && (t = {
					offset: Math.max(0, (e.message_total || 0) - 20),
					query: ""
				}, e = L(await this.api.operate({
					operation: "view",
					scope: R(r.scope),
					...t,
					limit: 20
				}))), i === this.generation && a === B(this.snapshot.view?.scope) && e.revision >= this.snapshot.view.revision && (t && this.writeLocal("position:" + a, t), this.publish({
					view: e,
					...t || {},
					...["succeeded", "completed"].includes(s.status) ? { lastFailedJob: null } : {},
					notice: s.status === "succeeded" || s.status === "completed" ? "本次结果已保存。" : "本次请求已结束，请查看状态与恢复操作。"
				}), this.live && this.loadOutline());
			}
		} catch (t) {
			i === this.generation && a === B(this.snapshot.view?.scope) && (t.code === "ST_REQUEST_NOT_FOUND" && this.snapshot.attempt?.request_id === e ? (this.writeLocal("request:" + B(r.scope), null), this.publish({
				attempt: null,
				error: t.message,
				notice: "原请求未登记，草稿保留；确认输入后可重新发送。"
			})) : this.publish({ error: t.message }));
		}
	}
	async archive(e, t = !1) {
		try {
			let n = L(await this.api.operate({
				operation: "archive_source",
				source_id: e,
				request_id: this.makeId(),
				confirmed: t
			}));
			this.publish({
				archive: {
					...n,
					source_id: e
				},
				notice: n.dependencies?.length && !t ? "此来源仍被引用，请核对依赖后确认归档。" : "来源已归档，原件与已有采用记录保留。"
			}), this.catalog();
		} catch (e) {
			this.publish({ error: e.message });
		}
	}
}, q = (e, t) => !!e?.source_id && !!t?.source_id && e.source_id === t.source_id && e.version === t.version, J = (e) => e?.source_id ? `${e.source_id}:${e.version ?? ""}` : "", Y = (e) => e?.source_id ? JSON.stringify([e.source_id, e.version]) : "", X = (e, t = null) => {
	try {
		let n = JSON.parse(e);
		if (!Array.isArray(n)) return null;
		let [r, i, a] = n;
		if (!r) return null;
		let o = t?.sources?.find((e) => e?.source_id === r), s = o?.versions?.find((e) => e?.version === i), c = a || s?.filename || o?.filename || "";
		return c ? {
			source_id: r,
			version: i,
			filename: c
		} : {
			source_id: r,
			version: i
		};
	} catch {
		return null;
	}
}, Z = (e, t, n = "未命名资料") => {
	if (!t) return n;
	if (typeof t == "string") return e?.sources?.find((e) => e?.source_id === t)?.filename || n;
	let r = e?.sources?.find((e) => e?.source_id === t.source_id), i = r?.versions?.find((e) => e?.version === t.version);
	return t.filename || i?.filename || r?.filename || n;
}, ce = (e, t = "主线") => {
	let n = e?.scope?.branch_id;
	return (e?.branches || []).find((e) => e?.branch_id === n)?.title || e?.branch_title || t;
}, le = (e) => /^\s*(?:to\s*导演|@导演|导演\s*[:：,，]|【场外】)/i.test(String(e || "")), ue = (e) => e?.private_candidate === !0 || e?.classification === "private" || /(^|[^a-z])nsfw([^a-z]|$)/i.test(`${e?.identifier || ""} ${e?.name || ""}`) || /私人|私密|成人|情色|色情/.test(e?.name || ""), de = (e = []) => (e || []).filter((e) => e?.record_type === "preset_prompt" && e.enabled === !0 && e.is_divider !== !0).map((e) => e.identifier).filter(Boolean);
function fe(e = []) {
	let t = [], n = /* @__PURE__ */ new Map(), r = {
		id: "core",
		title: "基础与系统槽位",
		exclusive: !1
	};
	for (let i of e || []) {
		if (!i || i.record_type && i.record_type !== "preset_prompt") continue;
		let e = i.is_divider === !0, a = i.section_id || (e ? i.identifier || i.record_id || "core" : r.id) || "core", o = i.section_title || (e ? i.name || a : r.title) || "基础与系统槽位", s = typeof i.section_exclusive == "boolean" ? i.section_exclusive : e ? /选一|单选|互斥|choose\s*one/i.test(o) : a === r.id && r.exclusive;
		e && (r = {
			id: a,
			title: o,
			exclusive: s
		});
		let c = n.get(a);
		c ? (i.section_title && (c.title = i.section_title), typeof i.section_exclusive == "boolean" && (c.exclusive = i.section_exclusive)) : (c = {
			id: a,
			title: o,
			exclusive: s,
			items: []
		}, n.set(a, c), t.push(c)), e || c.items.push(i);
	}
	return t.filter((e) => e.items.length > 0);
}
function pe(e = [], t = [], n, { allowMulti: r = !1 } = {}) {
	let i = Array.isArray(t) ? t : [];
	if (!n) return i;
	if (i.includes(n)) return i.filter((e) => e !== n);
	let a = (e || []).find((e) => (e?.identifier || e?.record_id) === n);
	if (!a || a.is_divider === !0) return i;
	if (a.section_exclusive === !0 && !r && a.section_id) {
		let t = new Set((e || []).filter((e) => e && e.is_divider !== !0 && e.section_id === a.section_id).map((e) => e.identifier || e.record_id).filter(Boolean));
		return [...i.filter((e) => !t.has(e)), n];
	}
	return [...i, n];
}
function Q(e, t, n = null, r = null) {
	if (Array.isArray(t?.candidate_diff) && t.candidate_diff.length > 0) return t.candidate_diff.map((e) => typeof e == "string" ? {
		kind: "change",
		label: e
	} : e).filter((e) => e?.label);
	let i = [], a = e?.arrangement || {}, o = t?.arrangement || null;
	if (o) {
		let e = (e) => ({
			preset: "酒馆预设",
			literary: "文游文风"
		})[e] || e || "未设置";
		o.mode && o.mode !== a.mode && i.push({
			kind: "mode",
			label: `切换文风模式：${e(a.mode)} → ${e(o.mode)}`
		}), !q(o.preset, a.preset) && o.preset && i.push({
			kind: "preset",
			label: `更换预设：${Z(n, o.preset, "新预设")}`
		});
		let t = o.preset || a.preset, s = t && r && r[J(t)]?.data?.records || [], c = (e) => s.find((t) => (t.identifier || t.record_id) === e)?.name || e, l = new Set(a.enabled_prompt_ids || []), u = new Set(o.enabled_prompt_ids || []), d = [...u].filter((e) => !l.has(e)).map(c), f = [...l].filter((e) => !u.has(e)).map(c);
		d.length && i.push({
			kind: "prompt_on",
			label: `开启预设条目（${d.length}）：${d.slice(0, 6).join("、")}${d.length > 6 ? " 等" : ""}`
		}), f.length && i.push({
			kind: "prompt_off",
			label: `关闭预设条目（${f.length}）：${f.slice(0, 6).join("、")}${f.length > 6 ? " 等" : ""}`
		});
		let p = new Set(a.package_ids || []), m = new Set(o.package_ids || []), h = (e) => n?.style_packages?.find((t) => t.id === e)?.name || e, g = [...m].filter((e) => !p.has(e)).map(h), _ = [...p].filter((e) => !m.has(e)).map(h);
		if (g.length && i.push({
			kind: "package_on",
			label: `启用文风包：${g.join("、")}`
		}), _.length && i.push({
			kind: "package_off",
			label: `停用文风包：${_.join("、")}`
		}), (o.direction || "") !== (a.direction || "")) {
			let e = String(o.direction || "").trim();
			i.push({
				kind: "direction",
				label: e ? `更新文风指引：${e.slice(0, 60)}${e.length > 60 ? "…" : ""}` : "清空文风指引"
			});
		}
		(o.hard_rules || "") !== (a.hard_rules || "") && i.push({
			kind: "hard_rules",
			label: o.hard_rules ? "更新最高优先级硬规则" : "清空硬规则"
		});
	}
	let s = e?.selection || {}, c = t?.selection || null;
	if (c) {
		!q(c.character, s.character) && c.character && i.push({
			kind: "character",
			label: `切换角色卡：${Z(n, c.character, "角色卡")}`
		});
		let e = new Map((s.books || []).map((e) => [e.source_id, e]));
		for (let t of c.books || []) {
			let r = e.get(t.source_id), a = Z(n, t, "世界书");
			if (!r) i.push({
				kind: "book_add",
				label: `挂载世界书「${a}」（${t.record_ids?.length || 0} 条）`
			});
			else {
				(t.audience || "public") !== (r.audience || "public") && i.push({
					kind: "book_audience",
					label: `调整「${a}」可见范围：${t.audience}`
				}), !!t.disable_recursion != !!r.disable_recursion && i.push({
					kind: "book_recursion",
					label: t.disable_recursion ? `关闭「${a}」全书递归` : `恢复「${a}」全书递归`
				});
				let e = new Set(r.record_ids || []), n = new Set(t.record_ids || []), o = [...n].filter((t) => !e.has(t)).length, s = [...e].filter((e) => !n.has(e)).length;
				(o || s) && i.push({
					kind: "book_entries",
					label: `调整「${a}」条目：新增 ${o} 条，停用 ${s} 条`
				}), JSON.stringify(t.entry_overrides || {}) !== JSON.stringify(r.entry_overrides || {}) && i.push({
					kind: "book_overrides",
					label: `修改「${a}」条目插入/递归设置`
				});
			}
		}
		for (let e of s.books || []) (c.books || []).some((t) => t.source_id === e.source_id) || i.push({
			kind: "book_remove",
			label: `移出世界书「${Z(n, e, "世界书")}」`
		});
		JSON.stringify(c.chat || null) !== JSON.stringify(s.chat || null) && i.push({
			kind: "chat",
			label: "调整接续聊天范围"
		});
	}
	return !i.length && (o || c) && i.push({
		kind: "unchanged",
		label: "与当前剧场生效设置一致（暂无额外改动）"
	}), i;
}
var $ = (e) => e == null ? "" : typeof e == "string" ? e : JSON.stringify(e, null, 2), me = (e = []) => (e || []).filter((e) => e?.role === "assistant" && e.title && (e.heading === !0 || (e.character_count || 0) >= 800)), he = (e = []) => {
	let t = -Infinity;
	for (let n of e || []) if (Number.isInteger(n?.line)) {
		if (n.line < t) return !1;
		t = n.line;
	}
	return !0;
}, ge = (e) => Array.isArray(e) ? e.length : typeof e == "number" ? e : e && typeof e == "object" ? Object.keys(e).length : 0, _e = (e = []) => {
	let t = e || [], n = t[t.length - 1], r = t[t.length - 2];
	return n?.role === "assistant" && n?.origin === "model" && !n?.hidden && r?.role === "user" && r?.origin === "user" && !r?.hidden && n?.message_id ? n : null;
}, ve = (e) => String(e?.name ?? "").trim() || String(e?.comment ?? "").trim() || String(e?.record_id ?? ""), ye = (e) => (String(e?.name ?? "").trim() || String(e?.comment ?? "").trim()).toLowerCase(), be = (e) => Array.isArray(e?.key) ? e.key.filter(Boolean).map(String) : e?.key ? [String(e.key)] : [];
function xe(e, t, n = 76) {
	let r = String(e ?? "").replace(/\s+/g, " ").trim();
	if (!r) return null;
	let i = Math.max(1, Number(n) || 76), a = String(t ?? "").replace(/\s+/g, " ").trim();
	if (a) {
		let e = r.toLowerCase(), t = a.toLowerCase();
		if (e.length === r.length) {
			let n = e.indexOf(t);
			if (n >= 0) {
				let e = Math.min(a.length, i), t = Math.max(0, n - Math.floor((i - e) / 2)), o = Math.min(r.length, t + i);
				o - t < i && t > 0 && (t = Math.max(0, o - i));
				let s = Math.min(o, n + e);
				return {
					before: r.slice(t, n),
					match: r.slice(n, s),
					after: r.slice(s, o),
					prefix: t > 0 ? "…" : "",
					suffix: o < r.length ? "…" : "",
					matchedInText: !0
				};
			}
		} else {
			let e = new RegExp(a.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i").exec(r);
			if (e) {
				let t = e.index, n = Math.min(e[0].length, i), a = Math.max(0, t - Math.floor((i - n) / 2)), o = Math.min(r.length, a + i);
				o - a < i && a > 0 && (a = Math.max(0, o - i));
				let s = Math.min(o, t + n);
				return {
					before: r.slice(a, t),
					match: r.slice(t, s),
					after: r.slice(s, o),
					prefix: a > 0 ? "…" : "",
					suffix: o < r.length ? "…" : "",
					matchedInText: !0
				};
			}
		}
	}
	return {
		before: r.slice(0, i),
		match: "",
		after: "",
		prefix: "",
		suffix: r.length > i ? "…" : "",
		matchedInText: !1
	};
}
function Se({ books: e = [], directories: t = {}, catalog: n = null, character: r = null } = {}) {
	let i = Array.isArray(e) ? e : [], a = i.map(() => ({
		conflictRecordIds: /* @__PURE__ */ new Set(),
		conflictCount: 0,
		peersByRecordId: /* @__PURE__ */ new Map()
	})), o = /* @__PURE__ */ new Map(), s = i.map((e, i) => {
		if (!e) return null;
		let a = n?.sources?.find((t) => t?.source_id === e.source_id)?.kind || (r?.source_id === e.source_id ? "character" : "worldbook"), s = Z(n, e, "未命名世界书"), c = Y(e), l = t?.[J(e)];
		if (l?.status !== "ready") return null;
		let u = new Set(e.record_ids || []), d = /* @__PURE__ */ new Set(), f = (l.data?.records || []).filter((e) => e?.record_type === "worldbook_entry");
		for (let e of f) {
			if (!u.has(e.record_id)) continue;
			let t = ye(e);
			if (!t) continue;
			d.add(t);
			let n = o.get(t) || [];
			n.push({
				bookIndex: i,
				bookRef: c,
				bookName: s,
				bookKind: a,
				recordId: e.record_id
			}), o.set(t, n);
		}
		return {
			bookIndex: i,
			bookRef: c,
			bookName: s,
			bookKind: a,
			namedSet: d
		};
	});
	for (let e of o.values()) if (!(new Set(e.map((e) => e.bookIndex)).size < 2)) for (let t of e) {
		let n = a[t.bookIndex];
		n.conflictRecordIds.add(t.recordId);
		let r = n.peersByRecordId.get(t.recordId) || [], i = new Set(r.map((e) => e.bookIndex));
		for (let n of e) n.bookIndex === t.bookIndex || i.has(n.bookIndex) || (i.add(n.bookIndex), r.push({
			bookIndex: n.bookIndex,
			bookRef: n.bookRef,
			bookName: n.bookName,
			bookKind: n.bookKind
		}));
		n.peersByRecordId.set(t.recordId, r);
	}
	let c = 0;
	for (let e of a) e.conflictCount = e.conflictRecordIds.size, c += e.conflictCount;
	let l = [], u = s.filter((e) => e && e.bookKind === "character" && e.namedSet.size > 0), d = s.filter((e) => e && e.bookKind === "worldbook" && e.namedSet.size > 0);
	for (let e of u) for (let t of d) {
		let n = 0;
		for (let r of e.namedSet) t.namedSet.has(r) && (n += 1);
		let r = Math.min(e.namedSet.size, t.namedSet.size), i = Math.max(e.namedSet.size, t.namedSet.size);
		if (!r) continue;
		let a = n / r, o = n / i;
		(o >= .5 && (n >= 2 || i <= 2) || n >= 5 && a >= .5) && l.push({
			charBookIndex: e.bookIndex,
			charBookRef: e.bookRef,
			charBookName: e.bookName,
			wbBookIndex: t.bookIndex,
			wbBookRef: t.bookRef,
			wbBookName: t.bookName,
			overlapCount: n,
			ratio: o
		});
	}
	return l.sort((e, t) => t.overlapCount - e.overlapCount || t.ratio - e.ratio), {
		byBook: a,
		overlapPairs: l,
		totalConflictEntries: c
	};
}
var Ce = (e) => ({
	user_name: String(e?.user_name ?? ""),
	character_name: String(e?.character_name ?? ""),
	persona: String(e?.persona ?? "")
}), we = (e) => e == null || e === "" ? 12 : Number(e), Te = (e) => e?.source_id ? {
	source_id: String(e.source_id),
	version: e.version ?? null,
	start_line: e.start_line === "" || e.start_line == null ? "" : Number(e.start_line),
	end_line: e.end_line === "" || e.end_line == null ? "" : Number(e.end_line),
	include_hidden: e.include_hidden === !0
} : null, Ee = (e) => e?.source_id ? {
	source_id: String(e.source_id),
	version: e.version ?? null,
	page_ids: [...new Set((e.page_ids || []).map(String))].sort()
} : null, De = /* @__PURE__ */ new Set(["prevent_recursion", "exclude_recursion"]), Oe = (e, t) => {
	let n = {};
	for (let r of Object.keys(e || {}).sort()) {
		let i = e[r];
		if (!i || typeof i != "object") continue;
		let a = {};
		for (let e of Object.keys(i).sort()) {
			if (!t(e)) continue;
			let n = i[e];
			n != null && n !== "" && (a[e] = n);
		}
		Object.keys(a).length > 0 && (n[r] = a);
	}
	return n;
}, ke = (e) => Oe(e, () => !0), Ae = (e) => ({
	key: J(e),
	audience: e?.audience || "public",
	disable_recursion: e?.disable_recursion === !0,
	record_ids: [...new Set((e?.record_ids || []).map(String))].sort(),
	entry_overrides: ke(e?.entry_overrides),
	placement_overrides: Oe(e?.entry_overrides, (e) => !De.has(e)),
	recursion_overrides: Oe(e?.entry_overrides, (e) => De.has(e))
});
function je(e, t, n = null) {
	let r = !t || !t.chat && !t.character && !(t.books || []).length && !t.memory, i = e || {}, a = t || {}, o = (i.books || []).filter((e) => e?.source_id).map(Ae), s = (a.books || []).filter((e) => e?.source_id).map(Ae), c = new Map(s.map((e) => [e.key, e])), l = new Map(o.map((e) => [e.key, e])), u = 0, d = 0, f = 0, p = !1, m = !1;
	for (let e of o) {
		let t = c.get(e.key);
		if (!t) {
			u += 1;
			continue;
		}
		let n = new Set(e.record_ids), r = new Set(t.record_ids);
		for (let e of n) r.has(e) || (f += 1);
		for (let e of r) n.has(e) || (f += 1);
		(e.audience !== t.audience || JSON.stringify(e.placement_overrides) !== JSON.stringify(t.placement_overrides)) && (p = !0), (e.disable_recursion !== t.disable_recursion || JSON.stringify(e.recursion_overrides) !== JSON.stringify(t.recursion_overrides)) && (m = !0);
	}
	for (let e of s) l.has(e.key) || (d += 1);
	let h = JSON.stringify(Te(i.chat)) !== JSON.stringify(Te(a.chat)), g = !!i.character?.source_id != !!a.character?.source_id || !!i.character?.source_id && !q(i.character, a.character), _ = JSON.stringify(Ee(i.memory)) !== JSON.stringify(Ee(a.memory)), v = JSON.stringify(Ce(i.mapping)) !== JSON.stringify(Ce(a.mapping)), y = we(i.context_messages) !== we(a.context_messages), b = h || g || _ || v || y, x = u > 0 || d > 0 || f > 0 || p || m || b, S = [];
	if (u > 0 || d > 0) {
		let e = [];
		u > 0 && e.push(`+${u} 本`), d > 0 && e.push(`-${d} 本`), S.push(`世界书变动：${e.join(" / ")}`);
	}
	if (f > 0 && S.push(`已改 ${f} 条开关`), p && S.push("已改可见范围或深度"), m && S.push("已改递归设置"), b) {
		let e = [];
		(h || y) && e.push("聊天"), (g || v) && e.push("角色"), _ && e.push("记忆"), S.push(`已改${e.join("/")}设置`);
	}
	return {
		isDirty: x,
		isFirstAdopt: r,
		summaryText: x ? S.join(" · ") : r ? "" : "与当前分支一致",
		addedBooks: u,
		removedBooks: d,
		entryToggledCount: f,
		audienceOrOverrideChanged: p,
		recursionChanged: m,
		otherChanged: b
	};
}
//#endregion
//#region src/sillytavern/labels.js
var Me = {
	chat: "聊天记录",
	character: "角色卡",
	worldbook: "世界书",
	preset: "预设"
}, Ne = {
	character: "角色卡内嵌",
	worldbook: "独立世界书"
}, Pe = [
	{
		id: "all",
		label: "全部"
	},
	{
		id: "enabled",
		label: "已启用"
	},
	{
		id: "active",
		label: "常驻 / 命中"
	},
	{
		id: "disabled",
		label: "未启用"
	},
	{
		id: "conflict",
		label: "重名冲突"
	}
], Fe = {
	preset: "酒馆预设",
	literary: "文游文风"
}, Ie = {
	author: "只给导演",
	actor: "演员可用",
	public: "公开设定"
}, Le = {
	queued: "排队中",
	accepted: "已发送",
	pending: "处理中",
	running: "正在写",
	succeeded: "已完成",
	completed: "已完成",
	save_pending: "回复已收到，等待保存",
	failed: "失败",
	interrupted: "已中断",
	cancelled: "已中断",
	unknown: "结果还没确认"
}, Re = [
	"人物定义前",
	"人物定义后",
	"作者注顶部",
	"作者注底部",
	"按消息深度",
	"示例消息前",
	"示例消息后"
], ze = {
	send: "续写正文",
	discuss: "导演讨论",
	reroll: "重 Roll",
	adopt: "接续设置",
	apply: "文风编排",
	adopt_arrangement: "采用导演建议",
	branch: "创建分支",
	delete_branch: "删除分支",
	save_source_defaults: "存为全局默认",
	accept_partial: "保留局部正文",
	cancel_request: "停止生成",
	sort_messages: "按原始行号整理",
	speech_script: "朗读稿开关"
}, Be = {
	constant: "常驻，每次都发",
	primary_match: "主关键词命中",
	primary_and_secondary_rule: "主/次关键词规则通过",
	recursion_match: "递归关键词命中",
	no_primary_match: "没有主关键词命中",
	disabled_or_unsupported: "未启用或设置不支持",
	unsupported_scan_depth: "扫描深度不支持",
	unsupported_keys: "关键词格式不支持",
	unsupported_secondary_logic: "次关键词逻辑不支持",
	group_not_chosen: "同分组其余条目胜出",
	delay_until_recursion: "等待递归触发（仅递归扫描生效）",
	exclude_recursion: "已设排除递归扫描",
	author_only: "只给导演，不会发给演员",
	unsupported: "设置不支持"
};
function Ve(e) {
	let t = String(e || ""), n = t.match(/^probability_ready\((\d+)%\)$/);
	return n ? `预览概率 ${n[1]}%（${Number(n[1]) >= 50 ? "≥50% 预览命中" : "<50% 预览未中"}）` : (n = t.match(/^probability_hit\((\d+)%\)$/), n ? `按 ${n[1]}% 概率抽样命中` : (n = t.match(/^probability_missed\((\d+)%\)$/), n ? `按 ${n[1]}% 概率抽样未中` : Be[t] || ""));
}
function He(e, t, n, r) {
	return n ? (r || t?.audience || "public") === "author" || t?.reason === "author_only" ? {
		code: "author",
		label: "仅导演",
		tone: "author",
		detail: "只给导演看，不会发给演员"
	} : t ? t.executed ? t.reason === "constant" || t.trigger?.constant ? {
		code: "constant",
		label: "常驻生效",
		tone: "green",
		detail: Be.constant
	} : {
		code: "hit",
		label: "关键词命中",
		tone: "green",
		detail: Ve(t.reason) || "本次会带入请求"
	} : {
		code: "idle",
		label: "未触发",
		tone: "muted",
		detail: Ve(t.reason) || "当前上下文未触发"
	} : e?.source_settings?.constant === !0 ? {
		code: "constant",
		label: "常驻生效",
		tone: "green",
		detail: "原设为常驻；点击保存采用后实时生效"
	} : {
		code: "idle",
		label: "未触发",
		tone: "muted",
		detail: "保存采用后将按当前对话实时检测"
	} : {
		code: "disabled",
		label: "未启用",
		tone: "muted",
		detail: "当前未勾选启用"
	};
}
var Ue = [
	["message_count", "条消息"],
	["hidden_count", "条隐藏"],
	["message_with_swipes_count", "条含备选"],
	["entry_count", "条设定"],
	["embedded_entry_count", "条内嵌世界书"],
	["prompt_count", "个预设条目"],
	["enabled_count", "个原文件里开着"],
	["text_characters", "字正文"],
	["memory_extension_count", "处记忆扩展"]
], We = (e, t = {}) => {
	let n = Ue.filter(([e]) => t[e] != null && t[e] !== 0).map(([e, n]) => `${t[e]} ${n}`);
	return t.names?.length && n.unshift(t.names.join("、")), n.join(" · ") || "已读取，未提供条目计数";
}, Ge = (e) => {
	if (!e) return "";
	if (e.status === "error") return `没能导入：${Me[e.kind] || "文件"}`;
	let t = e.source?.version;
	return e.reused ? `这份文件以前存过，直接用了${t == null ? "" : ` v${t}`}` : `已保存：${Me[e.kind] || "文件"}${t == null ? "" : ` v${t}`}`;
};
//#endregion
//#region src/sillytavern/shared.jsx
function Ke(e) {
	if (typeof e == "number" && Number.isFinite(e)) return e;
	if (typeof e == "string" && e.trim()) {
		let t = Date.parse(e);
		if (Number.isFinite(t)) return t;
	}
	return null;
}
function qe({ data: e, label: t = "查看底层数据" }) {
	return e == null ? null : /* @__PURE__ */ I("details", {
		className: "st-raw-fold",
		children: [/* @__PURE__ */ I("summary", { children: t }), /* @__PURE__ */ I("pre", { children: $(e) })]
	});
}
function Je({ job: e, director: t = !1, onCancel: n }) {
	let [r] = M(() => Date.now()), [i, a] = M(() => Date.now());
	if (S(() => {
		a(Date.now());
		let e = setInterval(() => a(Date.now()), 1e3);
		return () => clearInterval(e);
	}, [e?.request_id]), !e) return null;
	let o = Ke(e.started_at || e.created_at) ?? e.localStartedAt ?? r, s = Math.max(0, Math.floor((i - o) / 1e3)), c = e.live_stream || {}, l = Number(c.char_count || 0) || 0, u = Number(c.thought_chunks || 0) || 0, d = !!(c.thinking || u > 0), f = typeof c.preview_text == "string" ? c.preview_text : "";
	return /* @__PURE__ */ I("article", {
		className: `st-live-card${t ? " is-director" : ""}`,
		role: "status",
		"aria-live": "polite",
		children: [/* @__PURE__ */ I("header", {
			className: "st-live-head",
			children: [/* @__PURE__ */ I("div", {
				className: "st-live-meta",
				children: [/* @__PURE__ */ I("strong", { children: t ? "正在与导演讨论…" : "正在续写…" }), /* @__PURE__ */ I("span", { children: [
					"已耗时 ",
					s,
					" 秒 / 已生成 ",
					l,
					" 字"
				] })]
			}), n && /* @__PURE__ */ I("button", {
				type: "button",
				className: "button small danger",
				onClick: () => n(e.request_id),
				children: "停止生成"
			})]
		}), f ? /* @__PURE__ */ I("div", {
			className: "st-live-preview",
			children: f
		}) : d ? /* @__PURE__ */ I("p", {
			className: "st-note",
			children: [
				"模型已连接，正在思考中…（已收到 ",
				u,
				" 段思考流）"
			]
		}) : /* @__PURE__ */ I("p", {
			className: "st-note",
			children: "正在等待模型返回首个片段…"
		})]
	});
}
function Ye({ job: e, pending: t = !1, onRetry: n, onAcceptPartial: r, onDismiss: i }) {
	if (!e) return null;
	let a = !!(e.has_partial || e.partial || (e.partial_char_count || 0) > 0);
	return /* @__PURE__ */ I("div", {
		className: "st-failed-bar",
		role: "alert",
		children: [/* @__PURE__ */ I("div", {
			className: "st-failed-copy",
			children: [
				/* @__PURE__ */ I("strong", { children: e.status === "interrupted" || e.status === "cancelled" ? "生成已停止" : "本次生成未完成" }),
				/* @__PURE__ */ I("p", { children: e.errorMessage || e.error?.detail || "请求没有正常完成。" }),
				e.hint && /* @__PURE__ */ I("small", { children: e.hint })
			]
		}), /* @__PURE__ */ I("div", {
			className: "st-actions",
			children: [
				!a && n && /* @__PURE__ */ I("button", {
					type: "button",
					className: "button small primary",
					disabled: t,
					onClick: () => n(e.request_id),
					children: "重试"
				}),
				a && r && /* @__PURE__ */ I("button", {
					type: "button",
					className: "button small primary",
					disabled: t,
					onClick: () => r(e.request_id),
					children: "保留已生成的正文"
				}),
				i && /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					disabled: t,
					onClick: i,
					children: "关闭"
				})
			]
		})]
	});
}
var Xe = /<\/?(?:Gal|game_start|game_end|game_content|chat_content|main_text|content|output|response)\b[^>]*>/gi;
function Ze(e) {
	let t = [], n = (e) => (t.push(e), `\u0000STBLK${t.length - 1}\u0000`), r = String(e || "");
	return r = r.replace(/<!--\s*code\s*-->[\s\S]*?(?:<!--\s*\/code\s*-->|$)/gi, n), r = r.replace(/(?:^|\n)[ \t]*(?:`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:\n[ \t]*(?:`{3,}|~{3,})[ \t]*(?=\n|$)|$)/g, (e) => e.startsWith("\n") ? "\n" + n(e.slice(1)) : n(e)), r = r.replace(/<!doctype\s+html\b[\s\S]*?<\/html\s*>/gi, n), {
		masked: r,
		restore: (e) => e.replace(/\u0000STBLK(\d+)\u0000/g, (e, n) => t[Number(n)] ?? "")
	};
}
function Qe(e, t) {
	let n = String(e || "").replace(/<tidal_memory\b[^>]*>[\s\S]*?<\/tidal_memory>/gi, ""), { masked: r, restore: i } = Ze(n), a = r;
	a = a.replace(/<tableEdit\b[^>]*>([\s\S]*?)<\/tableEdit>/gi, (e, n) => {
		let r = String(n || "").replace(/<!--\s*-->/g, "").trim();
		if (!r) return "";
		let i = r.replace(/^<!--\s*([\s\S]*?)\s*-->$/, "$1").trim();
		return i && t.push({
			label: "状态表记录",
			text: i
		}), "";
	}), a = a.replace(/<(?:thinking|think|cot)\b[^>]*>([\s\S]*?)<\/(?:thinking|think|cot)>/gi, (e, n) => {
		let r = String(n || "").trim();
		return r && t.push({
			label: "思考过程",
			text: r
		}), "";
	}), a = a.replace(Xe, "").replace(/<!--\s*-->/g, "").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n");
	let o = i(a);
	return o === n ? o : o.trim();
}
function $e(e) {
	let t = typeof e == "string" ? e : $(e), n = [...t.matchAll(/<tidal_memory\b[^>]*>([\s\S]*?)<\/tidal_memory>/gi)].map((e) => e[1]), r = [], { masked: i, restore: a } = Ze(t), o = [...i.matchAll(/<prose\b[^>]*>([\s\S]*?)<\/prose>/gi)];
	if (o.length > 0) {
		let e = [], s = [], c = [], l = 0;
		o.forEach((t, n) => {
			let o = Qe(a(i.slice(l, t.index)), r).trim();
			if (o) {
				let t = n === 0 ? "before" : "after";
				e.push({
					position: t,
					text: o
				}), c.push({
					type: "addon",
					position: t,
					text: o
				});
			}
			let u = Qe(a(t[1]), r);
			u && (s.push(u), c.push({
				type: "prose",
				text: u
			})), l = t.index + t[0].length;
		});
		let u = Qe(a(i.slice(l)), r).trim();
		return u && (e.push({
			position: "after",
			text: u
		}), c.push({
			type: "addon",
			position: "after",
			text: u
		})), {
			original: t,
			prose: s.length === 1 ? s[0] : s.map((e) => e.trim()).filter(Boolean).join("\n\n"),
			memories: n,
			folds: r,
			addons: e,
			blocks: c
		};
	}
	return {
		original: t,
		prose: Qe(t, r),
		memories: n,
		folds: r,
		addons: [],
		blocks: null
	};
}
var et = [
	"ready",
	"failed",
	"cancelled"
], tt = 700;
function nt(e) {
	let t = String(e || ""), n = [], r = t.replace(/\[[^\[\]\n]*\]/g, (e) => (n.push(e), `\u0001${n.length - 1}\u0001`)), i = (e) => e.replace(/\u0001(\d+)\u0001/g, (e, t) => n[Number(t)] || ""), a = [], o = "";
	for (let e of r.split(/(?<=[。！？!?…；;.])\s*/)) for (o += e; o.length > tt;) a.push(o.slice(0, tt)), o = o.slice(tt);
	o.trim() && a.push(o);
	let s = a.map((e) => i(e.trim())).filter(Boolean);
	return s.length ? s : [t.trim()];
}
var rt = /(?:said|asked|replied|answered|whispered|murmured|called|snapped|growled|laughed|sighed|added|continued|began|muttered|shouted|yelled|offered|admitted|explained|told|spoke|breathed|说|问|答|道|喊|叫|低语|嘟囔|喃喃|笑道|骂道|补充|解释|开口|回应|回答)\s*[,，:：]?\s*$/i, it = /^\s*[,，]?\s*(?:(?:he|she|they|it|I|you|[A-Z][a-z]+)\s*)?(?:said|asked|replied|answered|whispered|murmured|called|snapped|growled|laughed|sighed|added|continued|began|muttered|shouted|yelled|offered|admitted|explained|told|spoke|breathed)\b/i, at = /^\s*[,，]?\s*(?:他|她|它|我|你)?\s*(?:说|问|答|道|喊|叫|低语|嘟囔|喃喃|笑道|骂道|补充|解释|开口|回应|回答)/;
function ot(e, t) {
	let n = t[0].replace(/^["“]|["”]$/g, "").trim();
	if (!n) return !1;
	if (/[.!?…。！？—]/.test(n)) return !0;
	let r = e.slice(Math.max(0, t.index - 100), t.index), i = e.slice(t.index + t[0].length, t.index + t[0].length + 100);
	return rt.test(r) || it.test(i) || at.test(i) || /[:：]\s*$/.test(r) ? !0 : n.length >= 24 && /\s/.test(n);
}
function st(e) {
	return String(e || "").replace(/^["“”「」『』']+/, "").replace(/["“”「」『』']+$/, "").replace(/[“”]/g, "\"").replace(/[‘’]/g, "'").replace(/\s+/g, " ").trim();
}
function ct(e, t, n) {
	let r = (n || []).filter((e) => e && e.source && e.text), i = [...r], a = (e) => {
		let t = String(e || ""), n = st(t), r = i.findIndex((e) => {
			if (t.includes(e.source)) return !0;
			let r = st(e.source);
			return !n || !r ? !1 : n === r || r.length >= 6 && n.includes(r);
		});
		return r < 0 ? null : i.splice(r, 1)[0];
	}, o = [], s = "", c = 0, l = () => {
		s.trim() && o.push({
			kind: "st_text",
			text: s,
			speaker: "narrator"
		}), s = "";
	}, u = /("[^"]*"|“[^”]*”|「[^」]*」|『[^』]*』)/g, d;
	for (; d = u.exec(e);) {
		let n = a(d[0]);
		n || !r.length && ot(e, d) ? (s += e.slice(c, d.index), l(), o.push(n ? {
			kind: "st_say",
			text: n.text,
			speaker: n.speaker || t || "narrator"
		} : {
			kind: "st_text",
			text: d[0],
			speaker: t || "narrator"
		})) : s += e.slice(c, d.index) + d[0], c = d.index + d[0].length;
	}
	if (s += e.slice(c), l(), o.length === 1 && o[0].kind === "st_text" && o[0].speaker === "narrator" && r.length) {
		let n = st(e), i = n ? r.find((e) => st(e.source) === n) : null;
		if (i) return [{
			kind: "st_say",
			text: i.text,
			speaker: i.speaker || t || "narrator"
		}];
	}
	return o.filter((e) => String(e.text || "").trim());
}
function lt({ text: e, speaker: t, scripts: n, request: r, requestAudio: i }) {
	let [a, o] = M("idle"), [s, c] = M(""), [l, u] = M(""), d = j(null), f = j(/* @__PURE__ */ new Set()), p = j(/* @__PURE__ */ new Set()), m = j(0), h = (e) => {
		f.current.delete(e) && URL.revokeObjectURL(e);
	}, g = () => {
		for (let e of p.current) r(`/speech/jobs/${encodeURIComponent(e)}/cancel`, {}).catch(() => {});
		p.current.clear();
	}, _ = () => {
		m.current += 1, d.current &&= (d.current.onended = null, d.current.onerror = null, d.current.pause(), null), g();
		for (let e of f.current) URL.revokeObjectURL(e);
		f.current.clear(), o("idle"), u("");
	};
	if (S(() => _, []), !r || !i || !String(e || "").trim()) return null;
	let v = async (e, n) => {
		let a = await r("/speech/jobs", {
			request_id: `stread-${Date.now()}-${e.index}-${Math.random().toString(36).slice(2, 8)}`,
			kind: e.kind || "st_text",
			text: e.text,
			speaker: e.speaker || t || "narrator"
		});
		if (m.current !== n) return null;
		if (a?.ok === !1) throw Error(a.error?.detail || "朗读没有开始。");
		let o = a?.job;
		if (!o?.job_id) throw Error("朗读没有开始。");
		p.current.add(o.job_id);
		for (let e = 0; e < 120 && !et.includes(o.status); e += 1) {
			if (m.current !== n) return g(), null;
			await new Promise((e) => setTimeout(e, 400));
			let e = await r(`/speech/jobs/${encodeURIComponent(o.job_id)}`);
			if (m.current !== n) return g(), null;
			if (e?.ok === !1) throw Error(e.error?.detail || "朗读失败。");
			o = e?.job || o;
		}
		if (p.current.delete(o.job_id), o.status !== "ready") throw Error(o.error?.detail || (o.status === "failed" ? "朗读失败。" : "朗读超时。"));
		if (m.current !== n) return null;
		let { blob: s } = await i(`/speech/audio/${encodeURIComponent(o.audio_id)}`);
		if (m.current !== n) return null;
		let c = URL.createObjectURL(s);
		return f.current.add(c), { url: c };
	}, y = async (e, t, n, r) => {
		let i = new Audio(e);
		return d.current = i, o("playing"), u(n > 1 ? `第 ${t + 1}/${n} 段` : ""), await new Promise((e) => {
			i.onended = e, i.onerror = e, i.play().catch(e);
		}), d.current === i && (d.current = null), h(e), m.current === r;
	};
	return /* @__PURE__ */ I("span", {
		className: "st-read-aloud",
		children: [
			/* @__PURE__ */ I("button", {
				type: "button",
				className: "st-speak",
				onClick: async () => {
					if (a === "working" || a === "playing") {
						_();
						return;
					}
					let r = ++m.current;
					o("working"), c(""), u("");
					try {
						let i = ct(e, t, n), a = [];
						for (let e of i) for (let t of nt(e.text)) a.push({
							text: t,
							kind: e.kind,
							speaker: e.speaker,
							index: a.length
						});
						if (!a.length) throw Error("这段没有可朗读的文字。");
						let s = /* @__PURE__ */ new Map(), c = (e) => e >= a.length ? null : (s.has(e) || s.set(e, v(a[e], r).then((e) => ({ value: e }), (e) => ({ error: e }))), s.get(e));
						for (let e = 0; e < Math.min(a.length, 3); e += 1) c(e);
						for (let e = 0; e < a.length; e += 1) {
							let t = await c(e);
							if (m.current !== r) return;
							if (t?.error) throw t.error;
							if (!t?.value || !await y(t.value.url, e, a.length, r)) return;
							c(e + 2 + 1);
						}
						m.current === r && (o("idle"), u(""));
					} catch (e) {
						if (m.current !== r) return;
						d.current &&= (d.current.pause(), null), g();
						for (let e of f.current) URL.revokeObjectURL(e);
						f.current.clear(), o("error"), c(e.message || "朗读失败。");
					}
				},
				"aria-label": a === "playing" || a === "working" ? "停止朗读这一段" : "朗读这一段",
				title: a === "error" && s ? s : "朗读这一段",
				children: a === "working" ? "◌" : a === "playing" ? "■" : "🔊"
			}),
			a === "error" && s && /* @__PURE__ */ I("small", { children: s }),
			a === "playing" && l && /* @__PURE__ */ I("small", { children: l })
		]
	});
}
var ut = /(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`|"[^"\n]+"|“[^”\n]+”)/g;
function dt(e, t) {
	let n = [], r = 0, i, a = 0;
	for (ut.lastIndex = 0; i = ut.exec(e);) {
		i.index > r && n.push(e.slice(r, i.index));
		let o = i[0], s = `${t}-${a++}`;
		o.startsWith("**") ? n.push(/* @__PURE__ */ I("strong", { children: o.slice(2, -2) }, s)) : o.startsWith("`") ? n.push(/* @__PURE__ */ I("code", {
			className: "st-inline-code",
			children: o.slice(1, -1)
		}, s)) : o.startsWith("\"") || o.startsWith("“") ? n.push(/* @__PURE__ */ I("span", {
			className: "st-quote",
			children: o
		}, s)) : n.push(/* @__PURE__ */ I("em", { children: o.slice(1, -1) }, s)), r = i.index + o.length;
	}
	return r < e.length && n.push(e.slice(r)), n;
}
function ft(e, t) {
	return e.split("\n").flatMap((e, n) => n === 0 ? [e] : [/* @__PURE__ */ I("br", {}, `${t}-br${n}`), e]);
}
async function pt(e) {
	let t = String(e ?? "");
	try {
		let e = globalThis.window?.host?.clipboard?.writeText;
		if (typeof e == "function") {
			let n = await e(t);
			if (!n || n.ok !== !1) return !0;
		}
	} catch {}
	try {
		if (globalThis.navigator?.clipboard?.writeText) return await globalThis.navigator.clipboard.writeText(t), !0;
	} catch {}
	return !1;
}
function mt({ text: e, label: t = "代码块" }) {
	let [n, r] = M(!1);
	return /* @__PURE__ */ I("details", {
		className: "st-code",
		children: [
			/* @__PURE__ */ I("summary", { children: t }),
			/* @__PURE__ */ I("div", {
				className: "st-code-tools",
				children: /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					onClick: async () => {
						await pt(e) && (r(!0), setTimeout(() => r(!1), 1500));
					},
					children: n ? "已复制" : "复制"
				})
			}),
			/* @__PURE__ */ I("pre", { children: e })
		]
	});
}
var ht = /* @__PURE__ */ new Set(/* @__PURE__ */ "div.span.p.br.hr.b.strong.i.em.u.s.strike.del.ins.small.sub.sup.h1.h2.h3.h4.h5.h6.blockquote.ul.ol.li.dl.dt.dd.table.thead.tbody.tfoot.tr.td.th.caption.details.summary.code.pre.figure.figcaption.section.article.header.footer.aside.mark.abbr.time.ruby.rt.rp.wbr".split(".")), gt = /* @__PURE__ */ new Set([
	"script",
	"style",
	"iframe",
	"object",
	"embed",
	"link",
	"meta",
	"base",
	"form",
	"input",
	"button",
	"textarea",
	"select",
	"option",
	"template",
	"noscript",
	"svg",
	"math",
	"video",
	"audio",
	"source",
	"track",
	"canvas",
	"portal"
]), _t = /* @__PURE__ */ new Set([
	"class",
	"style",
	"title",
	"colspan",
	"rowspan",
	"start",
	"dir",
	"lang"
]), vt = /* @__PURE__ */ new Set(/* @__PURE__ */ "color.background.background-color.border.border-top.border-right.border-bottom.border-left.border-width.border-style.border-color.border-radius.border-top-left-radius.border-top-right-radius.border-bottom-left-radius.border-bottom-right-radius.border-collapse.padding.padding-top.padding-right.padding-bottom.padding-left.margin.margin-top.margin-right.margin-bottom.margin-left.font.font-family.font-size.font-weight.font-style.font-variant.line-height.letter-spacing.word-spacing.text-align.text-transform.text-decoration.text-indent.text-shadow.white-space.vertical-align.max-width.min-width.width.height.max-height.min-height.display.gap.row-gap.column-gap.flex.flex-direction.flex-wrap.flex-grow.flex-shrink.flex-basis.align-items.align-self.justify-content.box-shadow.opacity.list-style.list-style-type.overflow.overflow-wrap.word-break".split(".")), yt = /<\/?(?:div|span|p|br|b|strong|i|em|u|s|hr|h[1-6]|blockquote|ul|ol|li|dl|dt|dd|table|thead|tbody|tfoot|tr|td|th|caption|details|summary|small|sub|sup|code|pre|figure|figcaption|section|article|header|footer|aside|mark|abbr|time)\b[^>]*>/i, bt = /(?:<!doctype\s+html\b|<html\b|<head\b|<body\b|<style\b|<script\b|<button\b|<input\b|<select\b|<textarea\b|<form\b|<svg\b|<canvas\b|\bon[a-z]+\s*=)/i, xt = 32768;
function St(e) {
	return bt.test(String(e || ""));
}
function Ct(e) {
	return String(e ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function wt(e) {
	return JSON.stringify(String(e ?? "")).replace(/</g, "\\u003c").replace(/>/g, "\\u003e").replace(/&/g, "\\u0026").replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029");
}
function Tt(e) {
	let t = String(e ?? ""), n = 2166136261;
	for (let e = 0; e < t.length; e++) n ^= t.charCodeAt(e), n = Math.imul(n, 16777619);
	return (n >>> 0).toString(36);
}
function Et(e, t) {
	return `<style data-st-sandbox-base>
html,body{margin:0;font-family:system-ui,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;}
code,pre{font-family:"Cascadia Mono",Consolas,ui-monospace,monospace;}
[data-st-toast]{position:fixed;right:12px;bottom:12px;max-width:min(360px,calc(100vw - 24px));padding:7px 12px;border-radius:6px;background:rgba(20,22,20,.92);color:#f4ead5;border:1px solid rgba(245,166,35,.45);font-size:12px;line-height:1.45;z-index:2147483647;pointer-events:none;box-shadow:0 4px 14px rgba(0,0,0,.35);}
</style><script data-st-sandbox-bridge>
(function(){
  var CARD_ID = ${wt(e)};
  var USER_NAME = ${wt(t?.userName || "")};
  var CHAR_NAME = ${wt(t?.charName || "")};
  var lastGestureAt = 0;
  function markGesture(ev){
    if (!ev || ev.isTrusted === true) lastGestureAt = Date.now();
  }
  ['pointerdown','mousedown','touchend','keydown','click'].forEach(function(evt){
    document.addEventListener(evt, markGesture, true);
  });
  function hasUserGesture(){
    if (navigator.userActivation && navigator.userActivation.isActive) return true;
    return (Date.now() - lastGestureAt) <= 3000;
  }
  function post(payload){
    if (!window.parent || window.parent === window) return;
    try { window.parent.postMessage(Object.assign({ id: CARD_ID }, payload), '*'); } catch (_e) {}
  }
  var toastTimer = 0;
  function showToast(msg){
    var text = String(msg == null ? '' : msg).trim();
    if (!text) return;
    try {
      var el = document.querySelector('[data-st-toast]');
      if (!el && document.body) {
        el = document.createElement('div');
        el.setAttribute('data-st-toast', '1');
        document.body.appendChild(el);
      }
      if (el) {
        el.textContent = text.slice(0, 240);
        el.style.display = 'block';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ if (el) el.style.display = 'none'; }, 2400);
      }
    } catch (_e) {}
  }
  function subMacros(input){
    var out = String(input == null ? '' : input);
    if (USER_NAME) out = out.replace(/\\{\\{user\\}\\}/gi, USER_NAME);
    if (CHAR_NAME) out = out.replace(/\\{\\{char\\}\\}/gi, CHAR_NAME);
    return out;
  }
  function runSlash(cmd){
    var raw = subMacros(cmd).trim();
    if (!raw) return Promise.resolve('');
    var unpiped = raw.replace(/\\s*\\|\\|?\\s*\\/(?:trigger|run|pass|flush\\w*)\\b[\\s\\S]*$/i, '').trim();
    var echoM = unpiped.match(/^\\/echo(?:\\s+[a-z0-9_-]+=(?:"[^"]*"|'[^']*'|[^\\s|]+))*\\s+([\\s\\S]+)$/i);
    if (echoM) { showToast(echoM[1]); return Promise.resolve(echoM[1]); }
    var sendM = unpiped.match(/^\\/(?:send|sendas|setinput|input)(?:\\s+[a-z0-9_-]+=(?:"[^"]*"|'[^']*'|[^\\s|]+))*\\s*(?:\\|\\s*)?([\\s\\S]+)$/i);
    var body = sendM ? sendM[1].trim() : (!raw.startsWith('/') ? raw : '');
    if (body) {
      if (!hasUserGesture()) return Promise.resolve('');
      post({ type: 'st-sandbox-action', action: 'fill_composer', text: body.slice(0, 32768) });
      showToast('已填入下方「继续写」草稿');
    }
    return Promise.resolve('');
  }
  window.triggerSlash = runSlash;
  window.triggerSlashWithResult = runSlash;
  window.substituteMacros = subMacros;
  window.substitudeMacros = subMacros;
  window.stSendToChat = function(text){ return runSlash('/send ' + String(text == null ? '' : text)); };
  window.TavernHelper = Object.assign({}, window.TavernHelper, {
    triggerSlash: runSlash,
    triggerSlashWithResult: runSlash,
    substitudeMacros: subMacros,
    substituteMacros: subMacros,
    createChatMessages: function(list){
      var first = Array.isArray(list) && list[0] ? (list[0].message || list[0].mes || list[0].text || '') : '';
      if (first) return runSlash('/send ' + first);
      return Promise.resolve();
    }
  });
  window.SillyTavern = Object.assign({}, window.SillyTavern, {
    getContext: function(){
      return {
        name1: USER_NAME || 'User',
        name2: CHAR_NAME || 'Character',
        substituteParams: subMacros,
        executeSlashCommandsWithOptions: function(cmd){ return runSlash(cmd); }
      };
    }
  });
  window.toastr = { info: showToast, success: showToast, warning: showToast, error: showToast };
  window.alert = function(msg){ showToast(msg); };
  function forwardCopy(text){
    var val = String(text == null ? '' : text);
    if (!val.trim() || !hasUserGesture()) return false;
    post({ type: 'st-sandbox-action', action: 'clipboard', text: val.slice(0, 32768) });
    showToast('已在卡片下方生成可填入/复制内容');
    return true;
  }
  try {
    var clipObj = {
      writeText: function(text){ forwardCopy(text); return Promise.resolve(); },
      readText: function(){ return Promise.resolve(''); }
    };
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      try { navigator.clipboard.writeText = clipObj.writeText; }
      catch (_e) { Object.defineProperty(navigator, 'clipboard', { configurable: true, get: function(){ return clipObj; } }); }
    } else {
      Object.defineProperty(navigator, 'clipboard', { configurable: true, get: function(){ return clipObj; } });
    }
  } catch (_e) {}
  try {
    var origExec = document.execCommand ? document.execCommand.bind(document) : null;
    document.execCommand = function(command, showUI, value){
      if (String(command || '').toLowerCase() === 'copy') {
        var selected = '';
        var active = document.activeElement;
        if (active && (active.tagName === 'TEXTAREA' || active.tagName === 'INPUT') && typeof active.value === 'string') {
          var s = active.selectionStart, e = active.selectionEnd;
          selected = (typeof s === 'number' && typeof e === 'number' && e > s) ? active.value.slice(s, e) : active.value;
        }
        if (!selected && window.getSelection) selected = String(window.getSelection() || '');
        if (forwardCopy(selected)) return true;
      }
      return origExec ? origExec(command, showUI, value) : false;
    };
  } catch (_e) {}
  var lastHeight = 0, rafId = 0;
  function measure(){
    rafId = 0;
    var body = document.body, docEl = document.documentElement;
    if (!body || !docEl) return;
    var bs = window.getComputedStyle(body);
    var mt = parseFloat(bs.marginTop) || 0, mb = parseFloat(bs.marginBottom) || 0, pb = parseFloat(bs.paddingBottom) || 0;
    var bodyRect = body.getBoundingClientRect();
    var h = Math.ceil(Math.max(bodyRect.height + mt + mb, body.offsetHeight + mt + mb, body.scrollHeight + mt + mb));
    var kids = body.children;
    for (var i = 0; i < kids.length; i++) {
      var el = kids[i];
      var tag = el.tagName;
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'LINK' || tag === 'META' || el.hasAttribute('data-st-toast')) continue;
      var st = window.getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden') continue;
      var r = el.getBoundingClientRect();
      var bottom = Math.ceil(r.bottom - bodyRect.top + pb + mt + mb);
      if (bottom > h) h = bottom;
    }
    if (!isFinite(h) || h < 56) h = 120;
    h = Math.min(4000, Math.max(56, h));
    if (Math.abs(h - lastHeight) >= 2) {
      lastHeight = h;
      post({ type: 'st-sandbox-height', height: h });
    }
  }
  function schedule(){
    if (!rafId) rafId = requestAnimationFrame(measure);
  }
  function bootObservers(){
    schedule();
    setTimeout(schedule, 80);
    setTimeout(schedule, 300);
    if (typeof ResizeObserver === 'function' && document.body) {
      var ro = new ResizeObserver(schedule);
      ro.observe(document.body);
    }
    if (typeof MutationObserver === 'function' && document.documentElement) {
      var mo = new MutationObserver(schedule);
      mo.observe(document.documentElement, { childList: true, subtree: true, attributes: true, characterData: true });
    }
    window.addEventListener('resize', schedule);
    document.addEventListener('click', function(){ schedule(); setTimeout(schedule, 120); }, true);
    document.addEventListener('input', schedule, true);
    document.addEventListener('toggle', schedule, true);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bootObservers);
  else bootObservers();
  window.addEventListener('load', schedule);
})();
\x3c/script>`;
}
function Dt(e, t, n = null) {
	let r = String(e ?? "");
	if (n?.userName) {
		let e = Ct(n.userName);
		r = r.replace(/\{\{user\}\}/gi, () => e);
	}
	if (n?.charName) {
		let e = Ct(n.charName);
		r = r.replace(/\{\{char\}\}/gi, () => e);
	}
	r = r.replace(/<meta\b[^>]*\bhttp-equiv\s*=\s*['"]?refresh\b[^>]*>/gi, "").replace(/<style(\b[^>]*)>([\s\S]*?)<\/style>/gi, (e, t, n) => `<style${t}>${String(n).replace(/@import\s+(?:url\(\s*)?['"]?(?:https?:)?\/\/[^'")\s;]+['"]?\s*\)?[^;]*;?/gi, "/* external @import stripped */")}</style>`).replace(/<link\b[^>]*\bhref\s*=\s*['"](?:https?:)?\/\/[^'"]*['"][^>]*>/gi, "");
	let i = Et(t, n), a = "<style data-st-sandbox-tail>html,body{height:auto !important;min-height:0 !important;overflow-y:visible !important;}</style>";
	if (/<head(?:\s[^>]*)?>/i.test(r)) {
		let e = r.replace(/<head(?:\s[^>]*)?>/i, (e) => e + i);
		return /<\/head\s*>/i.test(e) ? e = e.replace(/<\/head\s*>/i, (e) => a + e) : e += a, e;
	}
	return /<html(?:\s[^>]*)?>/i.test(r) ? r.replace(/<html(?:\s[^>]*)?>/i, (e) => `${e}<head><meta charset="utf-8">${i}${a}</head>`) : `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">${i}${a}</head><body>${r}</body></html>`;
}
function Ot() {
	return "stcard-" + Math.random().toString(36).slice(2, 10) + "-" + Date.now().toString(36);
}
function kt({ text: e, cardContext: t, onComposerFill: n }) {
	let r = j("");
	r.current ||= Ot();
	let [i, a] = M(0), [o, s] = M(220), [c, l] = M(!1), [u, d] = M(!1), [f, p] = M(""), [m, h] = M(""), g = j(null), _ = `${r.current}-${i}`, v = O(() => Tt(e), [e]), y = O(() => Dt(e, _, t), [
		e,
		_,
		t?.userName,
		t?.charName
	]), b = () => {
		let e = g.current?.contentWindow;
		if (e) try {
			e.postMessage({
				type: "st-sandbox-render",
				id: _,
				html: y
			}, "*");
		} catch {}
	};
	return S(() => {
		let e = (e) => {
			let t = g.current?.contentWindow;
			if (!t || e.source !== t) return;
			let r = e.data;
			if (r && typeof r == "object" && r.id === _) {
				if (r.type === "st-sandbox-ready") b();
				else if (r.type === "st-sandbox-height") {
					let e = Math.ceil(Number(r.height) || 0);
					Number.isFinite(e) && e >= 56 && s(Math.min(4e3, Math.max(56, e)));
				} else if (r.type === "st-sandbox-action" && typeof r.text == "string") {
					let e = r.text.slice(0, xt).trim();
					if (!e) return;
					r.action === "fill_composer" ? (n?.(e), p("已将卡片生成内容填入下方「继续写」输入框，确认后点「续写」即可发送。")) : r.action === "clipboard" && (h(e), d(!1), p("卡片已生成文本，可一键填入下方输入框或复制。"));
				}
			}
		};
		return window.addEventListener("message", e), () => window.removeEventListener("message", e);
	}, [
		_,
		y,
		n
	]), /* @__PURE__ */ I("div", {
		className: "st-html st-html-sandbox",
		children: [
			/* @__PURE__ */ I("iframe", {
				ref: g,
				className: "st-html-frame",
				title: "HTML 互动卡片",
				sandbox: "allow-scripts",
				referrerPolicy: "no-referrer",
				src: `/__st_sandbox__.html?id=${encodeURIComponent(_)}`,
				style: { height: `${o}px` },
				onLoad: b
			}, `${_}:${e.length}:${v}`),
			(f || m) && /* @__PURE__ */ I("div", {
				className: "st-html-bridge-bar",
				role: "status",
				children: [/* @__PURE__ */ I("span", { children: f }), m && /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [/* @__PURE__ */ I("button", {
						type: "button",
						className: "button small",
						onClick: async () => {
							m && await pt(m) && (d(!0), setTimeout(() => d(!1), 1500));
						},
						children: u ? "已复制" : "复制内容"
					}), n && /* @__PURE__ */ I("button", {
						type: "button",
						className: "button small primary",
						onClick: () => {
							n(m), p("已填入下方「继续写」输入框，确认后点「续写」即可发送。");
						},
						children: "填入下方「继续写」"
					})]
				})]
			}),
			/* @__PURE__ */ I("details", {
				className: "st-html-source",
				children: [
					/* @__PURE__ */ I("summary", { children: "源码" }),
					/* @__PURE__ */ I("div", {
						className: "st-code-tools",
						children: [/* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							onClick: () => {
								a((e) => e + 1), p(""), h(""), d(!1);
							},
							children: "重置卡片"
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							onClick: async () => {
								await pt(e) && (l(!0), setTimeout(() => l(!1), 1500));
							},
							children: c ? "已复制" : "复制"
						})]
					}),
					/* @__PURE__ */ I("pre", { children: e })
				]
			})
		]
	});
}
function At(e) {
	let t = String(e || "").split(";").map((e) => e.trim()).filter(Boolean);
	return t.length ? t.every((e) => {
		let t = e.indexOf(":");
		if (t < 1) return !1;
		let n = e.slice(0, t).trim().toLowerCase(), r = e.slice(t + 1).trim();
		return vt.has(n) && !!r && !/\\|url\s*\(|expression\s*\(|javascript:|@import|behavior\s*:|-moz-binding/i.test(r);
	}) : !1;
}
function jt(e) {
	if (typeof DOMParser > "u") return "";
	let t = new DOMParser().parseFromString("<body>" + e + "</body>", "text/html"), n = (e) => {
		for (let r of Array.from(e.childNodes)) {
			if (r.nodeType === 3) continue;
			if (r.nodeType !== 1) {
				r.remove();
				continue;
			}
			let e = String(r.tagName || "").toLowerCase();
			if (gt.has(e)) r.remove();
			else {
				for (let e of Array.from(r.attributes)) {
					let t = String(e.name || "").toLowerCase();
					(!_t.has(t) || t === "style" && !At(e.value)) && r.removeAttribute(e.name);
				}
				if (n(r), !ht.has(e)) {
					let e = t.createDocumentFragment();
					for (; r.firstChild;) e.appendChild(r.firstChild);
					r.replaceWith(e);
				}
			}
		}
	};
	return n(t.body), t.body.innerHTML;
}
function Mt({ text: e }) {
	let t = O(() => jt(e), [e]), [n, r] = M(!1);
	return t.trim() ? /* @__PURE__ */ I("div", {
		className: "st-html",
		children: [/* @__PURE__ */ I("div", {
			className: "st-html-body",
			dangerouslySetInnerHTML: { __html: t }
		}), /* @__PURE__ */ I("details", {
			className: "st-html-source",
			children: [
				/* @__PURE__ */ I("summary", { children: "源码" }),
				/* @__PURE__ */ I("div", {
					className: "st-code-tools",
					children: /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button",
						onClick: async () => {
							await pt(e) && (r(!0), setTimeout(() => r(!1), 1500));
						},
						children: n ? "已复制" : "复制"
					})
				}),
				/* @__PURE__ */ I("pre", { children: e })
			]
		})]
	}) : /* @__PURE__ */ I(mt, { text: e });
}
function Nt(e) {
	let t = String(e ?? "").split("\n"), n = [], r = 0;
	for (; r < t.length;) {
		let e = t[r];
		if (/^\s*$/.test(e)) {
			r += 1;
			continue;
		}
		if (/^\s*<!--\s*code\s*-->/i.test(e)) {
			let e = [];
			for (r += 1; r < t.length && !/^\s*<!--\s*\/code\s*-->/i.test(t[r]);) e.push(t[r]), r += 1;
			r += 1, n.push({
				type: "code",
				html: !0,
				text: e.join("\n")
			});
			continue;
		}
		let i = e.match(/^\s*(`{3,}|~{3,})\s*([^\s`~]*)/);
		if (i) {
			let e = i[1][0], a = i[1].length, o = (i[2] || "").toLowerCase(), s = RegExp(`^\\s*${e}{${a},}\\s*$`), c = RegExp(`^([\\s\\S]*\\S)\\s*${e}{${a},}\\s*$`), l = [];
			for (r += 1; r < t.length;) {
				if (s.test(t[r])) {
					r += 1;
					break;
				}
				let e = o === "html" || o === "htm" || o === "xhtml" ? t[r].match(c) : null;
				if (e && /<\/html\s*>/i.test(e[1])) {
					l.push(e[1]), r += 1;
					break;
				}
				l.push(t[r]), r += 1;
			}
			let u = l.join("\n"), d = o === "html" || o === "htm" || o === "xhtml", f = !o && /^\s*(?:<!--[\s\S]*?-->\s*)*(?:<!doctype\s+html\b|<html\b|<style\b[\s\S]*<\/style>\s*<[a-z])/i.test(u);
			n.push({
				type: "code",
				html: d || f,
				sandbox: d || f,
				text: u
			});
			continue;
		}
		if (/^\s*<!doctype\s+html\b/i.test(e)) {
			let e = [];
			for (; r < t.length;) {
				let n = t[r], i = n.match(/^([\s\S]*?<\/html\s*>)([\s\S]*)$/i);
				if (i) {
					e.push(i[1]);
					let n = i[2].trim();
					n ? t[r] = n : r += 1;
					break;
				}
				e.push(n), r += 1;
			}
			n.push({
				type: "code",
				html: !0,
				sandbox: !0,
				text: e.join("\n")
			});
			continue;
		}
		if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(e)) {
			n.push({ type: "hr" }), r += 1;
			continue;
		}
		let a = e.match(/^\s*(#{1,4})\s+(.*)$/);
		if (a) {
			n.push({
				type: "h",
				level: Math.min(4, a[1].length),
				text: a[2]
			}), r += 1;
			continue;
		}
		if (/^\s*>\s?/.test(e)) {
			let e = [];
			for (; r < t.length && /^\s*>\s?/.test(t[r]);) e.push(t[r].replace(/^\s*>\s?/, "")), r += 1;
			n.push({
				type: "quote",
				text: e.join("\n")
			});
			continue;
		}
		if (/^\s*(?:[-*+]|\d+\.)\s+/.test(e)) {
			let i = /^\s*\d+\./.test(e), a = [];
			for (; r < t.length && /^\s*(?:[-*+]|\d+\.)\s+/.test(t[r]);) a.push(t[r].replace(/^\s*(?:[-*+]|\d+\.)\s+/, "")), r += 1;
			n.push({
				type: "list",
				ordered: i,
				items: a
			});
			continue;
		}
		let o = [e];
		for (r += 1; r < t.length && !/^\s*$/.test(t[r]) && !/^\s*(?:#{1,4}\s|`{3,}|~{3,}|<!--\s*code|<!doctype\s+html\b|>\s?|(?:[-*+]|\d+\.)\s)/i.test(t[r]);) o.push(t[r]), r += 1;
		n.push({
			type: "p",
			text: o.join("\n")
		});
	}
	return n;
}
function Pt({ text: t, renderRead: n, cardContext: r = null, onComposerFill: i = null, translationMode: a = "off", translations: o = null }) {
	let s = Nt(t);
	if (!s.length) return null;
	let c = (a === "bilingual" || a === "zh_only") && o && typeof o == "object" ? a : "off", l = (e) => {
		if (c === "off") return "";
		let t = String(e ?? "").trim();
		if (!t) return "";
		let n = o[t];
		if (typeof n != "string") return "";
		let r = n.trim();
		return r && r !== t ? r : "";
	};
	return /* @__PURE__ */ I("div", {
		className: "st-md",
		children: s.map((t, a) => {
			if (t.type === "code") return t.html && (t.sandbox || St(t.text)) ? /* @__PURE__ */ I(kt, {
				text: t.text,
				cardContext: r,
				onComposerFill: i
			}, a) : t.html && yt.test(t.text) ? /* @__PURE__ */ I(Mt, { text: t.text }, a) : /* @__PURE__ */ I(mt, { text: t.text }, a);
			if (t.type === "hr") return /* @__PURE__ */ I("hr", {}, a);
			if (t.type === "h") return e.createElement(`h${t.level + 2}`, {
				key: a,
				className: "st-md-heading"
			}, dt(t.text, `h${a}`));
			if (t.type === "quote") {
				let r = l(t.text);
				return c === "zh_only" && r ? /* @__PURE__ */ I(e.Fragment, { children: [/* @__PURE__ */ I("blockquote", {
					className: "st-zh-only-quote",
					lang: "zh-CN",
					children: ft(r, `qzh${a}`)
				}), n?.(t.text)] }, a) : /* @__PURE__ */ I(e.Fragment, { children: [/* @__PURE__ */ I("blockquote", { children: [ft(t.text, `q${a}`), c === "bilingual" && r ? /* @__PURE__ */ I("span", {
					className: "st-bilingual-zh",
					lang: "zh-CN",
					children: ft(r, `qzh${a}`)
				}) : null] }), n?.(t.text)] }, a);
			}
			if (t.type === "list") return e.createElement(t.ordered ? "ol" : "ul", { key: a }, t.items.map((e, t) => {
				let r = l(e);
				return c === "zh_only" && r ? /* @__PURE__ */ I("li", {
					className: "st-zh-only-li",
					lang: "zh-CN",
					children: [ft(r, `lzh${a}-${t}`), n?.(e)]
				}, t) : /* @__PURE__ */ I("li", { children: [
					dt(e, `l${a}-${t}`),
					n?.(e),
					c === "bilingual" && r ? /* @__PURE__ */ I("span", {
						className: "st-bilingual-zh",
						lang: "zh-CN",
						children: ft(r, `lzh${a}-${t}`)
					}) : null
				] }, t);
			}));
			let o = l(t.text);
			return c === "bilingual" && o ? /* @__PURE__ */ I("div", {
				className: "st-bilingual-pair",
				children: [
					/* @__PURE__ */ I("p", { children: dt(t.text, `p${a}`) }),
					/* @__PURE__ */ I("p", {
						className: "st-bilingual-zh",
						lang: "zh-CN",
						children: ft(o, `pzh${a}`)
					}),
					n?.(t.text)
				]
			}, a) : c === "zh_only" && o ? /* @__PURE__ */ I(e.Fragment, { children: [/* @__PURE__ */ I("p", {
				className: "st-zh-only-p",
				lang: "zh-CN",
				children: ft(o, `pzh${a}`)
			}), n?.(t.text)] }, a) : /* @__PURE__ */ I(e.Fragment, { children: [/* @__PURE__ */ I("p", { children: dt(t.text, `p${a}`) }), n?.(t.text)] }, a);
		})
	});
}
function Ft(e) {
	return String(e ?? "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
function It(e, t, n) {
	let r = String(e ?? "");
	if (!t || !n) return r;
	let i = t === 2 ? Ft(n.userName || "") : String(n.userName || ""), a = t === 2 ? Ft(n.charName || "") : String(n.charName || "");
	return n.userName && (r = r.replace(/\{\{user\}\}/gi, () => i)), n.charName && (r = r.replace(/\{\{char\}\}/gi, () => a)), r;
}
function Lt(e, t = 0, n = null) {
	if (typeof e != "string" || !e) return null;
	let r = It(e, Number(t) || 0, n), i = r.match(/^\/([\s\S]+)\/([dgimsuvy]*)$/);
	if (i) {
		let e = new Set((i[2] || "").split(""));
		!e.has("g") && !e.has("y") && e.add("g");
		let t = [...e].join("");
		try {
			return new RegExp(i[1], t);
		} catch {
			return null;
		}
	}
	try {
		return new RegExp(r, "g");
	} catch {
		return null;
	}
}
function Rt(e, { role: t = null, depth: n = null, cardContext: r = null } = {}) {
	if (!Array.isArray(e) || !e.length) return [];
	let i = t === "user" ? 1 : t === "assistant" ? 2 : null, a = n != null && n !== "" && Number.isFinite(Number(n)) ? Number(n) : null, o = [];
	for (let t of e) {
		if (!t || typeof t != "object" || t.disabled === !0 || t.markdownOnly === !1 || t.promptOnly === !0 || Array.isArray(t.placement) && (!t.placement.length || i == null || !t.placement.includes(i))) continue;
		if (a !== null) {
			let e = t.minDepth != null && t.minDepth !== "" && Number.isFinite(Number(t.minDepth)) ? Number(t.minDepth) : null, n = t.maxDepth != null && t.maxDepth !== "" && Number.isFinite(Number(t.maxDepth)) ? Number(t.maxDepth) : null;
			if (e !== null && a < e || n !== null && a > n) continue;
		}
		let e = Lt(t.findRegex, t.substituteRegex, r);
		e && o.push({
			script: t,
			regex: e
		});
	}
	return o;
}
function zt(e, t) {
	let n = String(e ?? "");
	if (!Array.isArray(t) || !t.length) return n;
	for (let e of t) typeof e == "string" && e && (n = n.split(e).join(""));
	return n;
}
function Bt(e, t, n, r) {
	let i = zt(t, r), a = n.map((e) => e == null ? "" : zt(e, r));
	return String(e ?? "").replace(/(\$\$|\$&|\$\d{1,2}|\{\{match\}\})/gi, (e) => {
		if (e === "$$") return "$";
		if (e === "$&" || e.toLowerCase() === "{{match}}") return i;
		let t = e.slice(1);
		if (t.length === 2) {
			let n = Number(t);
			if (n >= 1 && n <= a.length) return a[n - 1];
			let r = Number(t[0]);
			return r >= 1 && r <= a.length ? a[r - 1] + t[1] : e;
		}
		let n = Number(t);
		return n >= 1 && n <= a.length ? a[n - 1] : e;
	});
}
function Vt(e) {
	return String(e ?? "").replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi, "").replace(/<script\b[^>]*>/gi, "").replace(/<(?:iframe|object|embed)\b[^>]*>[\s\S]*?<\/(?:iframe|object|embed)\s*>/gi, "").replace(/<(?:iframe|object|embed)\b[^>]*>/gi, "").replace(/\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, "").replace(/\b(href|src|action|formaction)\s*=\s*(["'])\s*(?:javascript|vbscript|data\s*:\s*text\/html):[\s\S]*?\2/gi, "$1=$2#$2");
}
function Ht(e, t, n) {
	let r = String(e ?? "");
	if (!r.trim()) return {
		changed: !1,
		segments: []
	};
	if (!t.length) return {
		changed: !1,
		segments: [{
			kind: n,
			text: r.trim()
		}]
	};
	let i = [], a = r, o = !1;
	for (let { script: e, regex: n } of t) {
		let t = typeof e.replaceString == "string" ? e.replaceString : "", r = Array.isArray(e.trimStrings) ? e.trimStrings : [];
		try {
			n.lastIndex = 0, a = a.replace(n, (e, ...n) => {
				let a = n[n.length - 1], s = typeof a == "object" && a && !Array.isArray(a) ? n.length - 3 : n.length - 2, c = n.slice(0, Math.max(0, s)), l = Bt(t, e, c, r);
				if (l !== e && (o = !0), St(l) || yt.test(l)) {
					let e = Vt(l);
					if (!e.trim()) return "";
					let t = i.length;
					return i.push({
						kind: St(e) ? "sandbox" : "html",
						text: e
					}), `\u0000STHTML${t}\u0000`;
				}
				return l;
			});
		} catch {
			continue;
		}
	}
	let s = [];
	for (let e of a.split(/(\u0000STHTML\d+\u0000)/g)) {
		if (!e) continue;
		let t = e.match(/^\u0000STHTML(\d+)\u0000$/);
		if (t) {
			let e = i[Number(t[1])];
			e && e.text.trim() && s.push(e);
			continue;
		}
		let r = e.trim();
		r && s.push({
			kind: n,
			text: r
		});
	}
	return {
		changed: o,
		segments: s
	};
}
function Ut(e, t = [], { defaultKind: n = "addon-md" } = {}) {
	let r = String(e ?? "");
	if (!r.trim()) return [];
	let { masked: i, restore: a } = Ze(r), o = i.split(/(<-TOWER_MOD->[\s\S]*?(?:<-END_MOD->|$))/g), s = [];
	for (let e of o) {
		if (!e) continue;
		let r = a(e);
		if (r.startsWith("<-TOWER_MOD->")) {
			let e = r.replace(/\s*<-END_MOD->\s*$/i, "").trimEnd(), n = Ht(e, t, "status");
			if (!n.changed && e !== r) {
				let e = Ht(r, t, "status");
				e.changed && (n = e);
			}
			for (let e of n.segments) s.push(e);
		} else {
			let e = Ht(r, t, n);
			for (let t of e.segments) s.push(t);
		}
	}
	return s;
}
function Wt(e) {
	let t = String(e ?? "").replace(/^\s*<-TOWER_MOD->\s*/i, "").replace(/\s*<-END_MOD->\s*$/i, "").trim();
	if (!t) return {
		rows: [],
		loose: []
	};
	let n = [], r = [];
	for (let e of t.split(/\r?\n/)) {
		let t = e.trimEnd();
		if (!t.trim()) continue;
		let i = t.match(/^\s*\{\{([^\n{}]+)\}\}\s*([\s\S]*)$/);
		i ? n.push({
			key: i[1].trim(),
			value: i[2].trim()
		}) : n.length > 0 ? n[n.length - 1].value = n[n.length - 1].value ? `${n[n.length - 1].value}\n${t.trim()}` : t.trim() : r.push(t.trim());
	}
	return {
		rows: n,
		loose: r
	};
}
function Gt({ text: e }) {
	let t = O(() => Wt(e), [e]);
	return !t.rows.length && !t.loose.length ? null : /* @__PURE__ */ I("aside", {
		className: "st-status-block",
		"aria-label": "状态栏",
		children: [
			/* @__PURE__ */ I("div", {
				className: "st-status-head",
				children: /* @__PURE__ */ I("span", { children: "状态栏" })
			}),
			t.loose.length > 0 && /* @__PURE__ */ I("p", {
				className: "st-status-loose",
				children: t.loose.join("\n")
			}),
			t.rows.length > 0 && /* @__PURE__ */ I("dl", {
				className: "st-status-list",
				children: t.rows.map((e, t) => /* @__PURE__ */ I("div", {
					className: "st-status-row",
					children: [/* @__PURE__ */ I("dt", { children: e.key }), /* @__PURE__ */ I("dd", { children: e.value || "—" })]
				}, `${e.key}-${t}`))
			})
		]
	});
}
function Kt(e, t = null, n = {}) {
	let r = $e(e), i = Rt(t, {
		role: n?.role ?? null,
		depth: n?.depth ?? null,
		cardContext: n?.cardContext ?? null
	}), a = Array.isArray(r.blocks) && r.blocks.length > 0 ? r.blocks.flatMap((e) => Ut(e.text, i, { defaultKind: e.type === "prose" ? "prose-md" : "addon-md" })) : Ut(r.prose, i, { defaultKind: "prose-md" }), o = [];
	for (let e of a) if (e.kind === "prose-md") {
		for (let t of Nt(e.text)) if (t.type === "p" || t.type === "quote") {
			let e = t.text.trim();
			e && o.push(e);
		} else if (t.type === "list") for (let e of t.items) {
			let t = e.trim();
			t && o.push(t);
		}
	}
	return o;
}
function qt({ text: e, speech: t, cardContext: n = null, onComposerFill: i = null, displayRegexScripts: a = null, role: o = null, depth: s = null, translationMode: c = "off", translations: l = null }) {
	let u = O(() => $e(e), [e]), d = t ? (e) => /* @__PURE__ */ I(lt, {
		text: e,
		speaker: t.speaker,
		scripts: t.scripts,
		request: t.request,
		requestAudio: t.requestAudio
	}) : null, f = O(() => Rt(a, {
		role: o,
		depth: s,
		cardContext: n
	}), [
		a,
		o,
		s,
		n?.userName,
		n?.charName
	]), p = O(() => Array.isArray(u.blocks) && u.blocks.length > 0 ? u.blocks.flatMap((e) => Ut(e.text, f, { defaultKind: e.type === "prose" ? "prose-md" : "addon-md" })) : Ut(u.prose, f, { defaultKind: "prose-md" }), [
		u.blocks,
		u.prose,
		f
	]), m = (e, t) => e.map((e, r) => {
		let a = `${t}-${r}`;
		return e.kind === "sandbox" ? /* @__PURE__ */ I(kt, {
			text: e.text,
			cardContext: n,
			onComposerFill: i
		}, a) : e.kind === "html" ? /* @__PURE__ */ I(Mt, { text: e.text }, a) : e.kind === "status" ? /* @__PURE__ */ I(Gt, { text: e.text }, a) : e.kind === "addon-md" ? /* @__PURE__ */ I("div", {
			className: "st-addon-block",
			children: /* @__PURE__ */ I(Pt, {
				text: e.text,
				cardContext: n,
				onComposerFill: i
			})
		}, a) : /* @__PURE__ */ I(Pt, {
			text: e.text,
			renderRead: d,
			cardContext: n,
			onComposerFill: i,
			translationMode: c,
			translations: l
		}, a);
	}), h = [];
	for (let e of p) if (e.kind === "prose-md") {
		let t = h[h.length - 1];
		t && t.kind === "prose-group" ? t.items.push(e) : h.push({
			kind: "prose-group",
			items: [e]
		});
	} else h.push(e);
	let g = u.folds || [], _ = (u.addons || []).length > 0 || p.some((e) => e.kind !== "prose-md");
	return /* @__PURE__ */ I(r, { children: [
		h.map((e, t) => e.kind === "prose-group" ? /* @__PURE__ */ I("div", {
			className: "st-prose",
			children: m(e.items, `prose-${t}`)
		}, `prose-grp-${t}`) : m([e], `flow-ext-${t}`)),
		g.map((e, t) => /* @__PURE__ */ I("details", {
			className: "st-memory",
			children: [/* @__PURE__ */ I("summary", { children: e.label }), /* @__PURE__ */ I("pre", { children: e.text })]
		}, `fold-${t}`)),
		u.memories.map((e, t) => /* @__PURE__ */ I("details", {
			className: "st-memory",
			children: [/* @__PURE__ */ I("summary", { children: ["旧记忆片段 ", t + 1] }), /* @__PURE__ */ I("pre", { children: e })]
		}, t)),
		(u.memories.length > 0 || g.length > 0 || u.original !== u.prose || _) && /* @__PURE__ */ I("details", {
			className: "st-original-fold",
			children: [/* @__PURE__ */ I("summary", { children: "完整原文与标记" }), /* @__PURE__ */ I("pre", { children: u.original })]
		})
	] });
}
function Jt({ values: e = [] }) {
	if (!e.length) return null;
	let t = /* @__PURE__ */ new Map();
	for (let n of e) {
		let e = n.detail || n.message || $(n), r = t.get(e) || {
			text: e,
			items: []
		};
		r.items.push(n), t.set(e, r);
	}
	let n = (e) => e.line ? `原行 ${e.line}` : e.record_id || "";
	return /* @__PURE__ */ I("ul", {
		className: "st-issues",
		children: [...t.values()].map((e, t) => /* @__PURE__ */ I("li", { children: [/* @__PURE__ */ I("strong", { children: e.text }), e.items.length === 1 ? n(e.items[0]) && /* @__PURE__ */ I("small", { children: n(e.items[0]) }) : /* @__PURE__ */ I("details", { children: [/* @__PURE__ */ I("summary", { children: [
			"共 ",
			e.items.length,
			" 条，点开看具体位置"
		] }), /* @__PURE__ */ I("ul", { children: e.items.map((e, t) => /* @__PURE__ */ I("li", { children: /* @__PURE__ */ I("small", { children: n(e) || `第 ${t + 1} 条` }) }, t)) })] })] }, t))
	});
}
function Yt({ records: e }) {
	if (!Array.isArray(e) || !e.length) return null;
	let t = (e, t) => t == null ? "未提供" : e === "position" ? Re[Number(t)] || {
		before: Re[0],
		after: Re[1],
		ANTop: Re[2],
		ANBottom: Re[3],
		atDepth: Re[4],
		EMTop: Re[5],
		EMBottom: Re[6]
	}[t] || $(t) : e === "role" && {
		system: "系统材料",
		user: "用户材料",
		assistant: "演员材料"
	}[t] || $(t);
	return /* @__PURE__ */ I("details", {
		className: "st-worldbook-layers",
		children: [/* @__PURE__ */ I("summary", { children: "世界书：原设置与此处的改动" }), e.map((e, n) => /* @__PURE__ */ I("section", { children: [
			/* @__PURE__ */ I("strong", { children: e.name || e.comment || e.source?.name || `条目 ${n + 1}` }),
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: [
					Ie[e.audience || e.source?.audience] || (e.audience === "author" ? "只给导演" : "公开设定"),
					" · ",
					e.executed ? "这次会发过去" : "这次不会发过去"
				]
			}),
			(e.source_values || e.effective_values) && /* @__PURE__ */ I("table", {
				className: "st-layer-table",
				children: [/* @__PURE__ */ I("thead", { children: /* @__PURE__ */ I("tr", { children: [
					/* @__PURE__ */ I("th", {
						scope: "col",
						children: "项目"
					}),
					/* @__PURE__ */ I("th", {
						scope: "col",
						children: "原设置"
					}),
					/* @__PURE__ */ I("th", {
						scope: "col",
						children: "这里"
					})
				] }) }), /* @__PURE__ */ I("tbody", { children: [
					["position", "位置"],
					["depth", "深度"],
					["role", "岗位"],
					["order", "顺序"]
				].map(([n, r]) => /* @__PURE__ */ I("tr", { children: [
					/* @__PURE__ */ I("th", {
						scope: "row",
						children: r
					}),
					/* @__PURE__ */ I("td", { children: t(n, e.source_values?.[n]) }),
					/* @__PURE__ */ I("td", { children: [t(n, e.effective_values?.[n]), Object.hasOwn(e.entry_overrides || {}, n) ? "（改过）" : ""] })
				] }, n)) })]
			}),
			/* @__PURE__ */ I(qe, { data: e })
		] }, n))]
	});
}
function Xt({ catalog: e, kinds: t, value: n, onChange: r, label: i, optional: a = !0 }) {
	let o = (e?.sources || []).filter((e) => (!e.archived || e.source_id === n?.source_id) && t.includes(e.kind));
	return /* @__PURE__ */ I("label", {
		className: "st-field",
		children: [i, /* @__PURE__ */ I("select", {
			value: Y(n),
			onChange: (t) => r(X(t.target.value, e)),
			children: [/* @__PURE__ */ I("option", {
				value: "",
				children: a ? "还没选" : "选一份已保存的资料"
			}), o.flatMap((e) => (e.versions || []).map((t) => /* @__PURE__ */ I("option", {
				disabled: e.archived && t.version !== n?.version,
				value: JSON.stringify([e.source_id, t.version]),
				children: [
					e.filename,
					" · v",
					t.version,
					e.archived ? " · 已收起（现在还在用）" : ""
				]
			}, `${e.source_id}:${t.version}`)))]
		})]
	});
}
function Zt({ records: e = [], selected: t, onToggle: n, onRead: r, preset: i = !1, renderControls: a, emptyText: o = "没有可显示的内容。", itemId: s }) {
	if (!e.length) return /* @__PURE__ */ I("p", {
		className: "st-note",
		children: o
	});
	let c = s || ((e) => e.record_id);
	return /* @__PURE__ */ I("div", {
		className: "st-record-directory",
		children: [/* @__PURE__ */ I("p", {
			className: "st-note",
			children: [
				"共 ",
				e.length,
				" 项",
				t ? `，已选 ${t.length} 项` : "",
				"；往下滚看全部。"
			]
		}), /* @__PURE__ */ I("ul", { children: e.map((e, o) => /* @__PURE__ */ I("li", { children: [
			/* @__PURE__ */ I("div", {
				className: "st-record-label",
				children: [n && /* @__PURE__ */ I("input", {
					type: "checkbox",
					"aria-label": `选择 ${e.name || e.comment || e.record_id}`,
					checked: t?.includes(c(e)) || !1,
					onChange: () => n(c(e))
				}), /* @__PURE__ */ I("div", { children: [
					/* @__PURE__ */ I("strong", { children: $(e.name || e.comment || e.field || e.identifier || e.record_id) }),
					/* @__PURE__ */ I("small", { children: [
						e.source_line ? `原行 ${e.source_line} · ` : "",
						$(e.role || e.slot || ""),
						e.is_system === !0 || e.hidden ? " · 隐藏" : "",
						e.depth == null ? "" : ` · 深度 ${e.depth}`,
						e.enabled === !1 ? " · 原文件里关着" : "",
						i && ue(e) ? " · 私人内容" : ""
					] }),
					e.record_type === "worldbook_entry" && /* @__PURE__ */ I("small", { children: [
						"原设置：位置 ",
						$(e.source_settings?.position ?? e.position) || "未提供",
						" · 深度 ",
						$(e.source_settings?.depth ?? e.depth ?? "未提供"),
						" · 岗位 ",
						$(e.source_settings?.role ?? e.role ?? "未映射"),
						e.source_settings?.constant === !0 ? " · 常驻" : "",
						e.source_settings?.disable === !0 || e.source_settings?.enabled === !1 ? " · 原文件里关着" : ""
					] })
				] })]
			}),
			r && /* @__PURE__ */ I("button", {
				type: "button",
				className: "text-button",
				onClick: () => r(e),
				children: "看原文"
			}),
			!r && !i && e.text != null && /* @__PURE__ */ I("details", { children: [/* @__PURE__ */ I("summary", { children: "看这一条" }), /* @__PURE__ */ I("pre", { children: $(e.text) })] }),
			a && t?.includes(c(e)) && a(e)
		] }, c(e) || o)) })]
	});
}
function Qt({ state: e, controller: t, blocked: n, title: i = "这次会带过去的内容" }) {
	let [a, o] = M([]), s = e.applyPreview;
	if (S(() => o([]), [s]), !s) return null;
	let c = s.response || {}, l = c.unsupported || [], u = l.filter((e) => e.severity === "info"), d = l.filter((e) => e.severity !== "info"), f = (() => {
		let e = /* @__PURE__ */ new Map();
		for (let t of d) {
			let n = t.code || "UNKNOWN", r = e.get(n) || {
				code: n,
				count: 0,
				details: [],
				items: []
			};
			r.count += 1, r.items.push(t), t.detail && !r.details.includes(t.detail) && r.details.push(t.detail), e.set(n, r);
		}
		return [...e.values()];
	})(), p = f.every((e) => a.includes(e.code));
	return /* @__PURE__ */ I("section", {
		className: "st-apply-preview",
		children: [
			/* @__PURE__ */ I("h3", { children: i }),
			(c.from_mode || c.to_mode) && /* @__PURE__ */ I("p", { children: [
				Fe[c.from_mode] || "还没设",
				" → ",
				Fe[c.to_mode] || Fe[s.arrangement?.mode]
			] }),
			c.selection_changed && /* @__PURE__ */ I("p", {
				className: "st-note",
				children: "这次会换掉角色、聊天范围、世界书用途或旧记忆页。"
			}),
			c.assembly && /* @__PURE__ */ I("p", {
				className: "st-note",
				children: [
					"这次会发 ",
					c.assembly.messages?.length || 0,
					" 条消息，共 ",
					c.assembly.character_count ?? "待确认",
					" 字。"
				]
			}),
			c.assembly?.author_note && /* @__PURE__ */ I("details", { children: [
				/* @__PURE__ */ I("summary", { children: "作者注的位置" }),
				/* @__PURE__ */ I("p", {
					className: "st-note",
					children: c.assembly.author_note.text || c.assembly.author_note.position || "已配置作者注"
				}),
				/* @__PURE__ */ I(qe, { data: c.assembly.author_note })
			] }),
			/* @__PURE__ */ I(Yt, { records: c.assembly?.worldbook }),
			u.length > 0 && /* @__PURE__ */ I("details", {
				className: "st-apply-notes",
				children: [/* @__PURE__ */ I("summary", { children: "这次怎么处理的（说明，不用确认）" }), /* @__PURE__ */ I(Jt, { values: u })]
			}),
			d.length > 0 && /* @__PURE__ */ I(r, { children: [
				/* @__PURE__ */ I("p", {
					className: "st-note",
					children: "下面这些这次不会按原样执行；同类只需确认一次，确认后可以继续："
				}),
				/* @__PURE__ */ I("details", {
					className: "st-apply-notes",
					children: [/* @__PURE__ */ I("summary", { children: [
						"具体明细（",
						d.length,
						" 条）"
					] }), /* @__PURE__ */ I(Jt, { values: d })]
				}),
				f.map((e) => /* @__PURE__ */ I("div", {
					className: "st-ack-group",
					children: [/* @__PURE__ */ I("label", {
						className: "st-check",
						children: [
							/* @__PURE__ */ I("input", {
								type: "checkbox",
								checked: a.includes(e.code),
								onChange: () => o(a.includes(e.code) ? a.filter((t) => t !== e.code) : [...a, e.code])
							}),
							"我知道了：",
							e.details[0] || e.code,
							e.count > 1 ? `（共 ${e.count} 处）` : ""
						]
					}), e.details.length > 1 && /* @__PURE__ */ I("details", { children: [/* @__PURE__ */ I("summary", { children: [
						"看具体位置（",
						e.count,
						" 处）"
					] }), /* @__PURE__ */ I(Jt, { values: e.items })] })]
				}, e.code)),
				/* @__PURE__ */ I("div", {
					className: "st-actions",
					children: /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button",
						disabled: p,
						onClick: () => o(f.map((e) => e.code)),
						children: [
							"全部确认（",
							f.length,
							" 类 / ",
							d.length,
							" 处）"
						]
					})
				})
			] }),
			/* @__PURE__ */ I("details", { children: [
				/* @__PURE__ */ I("summary", { children: "这次用的来源和选择" }),
				/* @__PURE__ */ I("dl", {
					className: "st-facts",
					children: [
						(c.arrangement || s.arrangement) && /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("dt", { children: "文风" }), /* @__PURE__ */ I("dd", { children: [Fe[(c.arrangement || s.arrangement).mode] || "未设", (c.arrangement || s.arrangement).preset ? ` · ${Z(e.catalog, (c.arrangement || s.arrangement).preset, "预设")}` : ""] })] }),
						(c.selection || s.selection)?.character && /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("dt", { children: "角色卡" }), /* @__PURE__ */ I("dd", { children: Z(e.catalog, (c.selection || s.selection).character, "角色卡") })] }),
						(c.selection || s.selection)?.books?.length > 0 && /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("dt", { children: "世界书" }), /* @__PURE__ */ I("dd", { children: (c.selection || s.selection).books.map((t) => Z(e.catalog, t, "世界书")).join("、") })] })
					]
				}),
				/* @__PURE__ */ I(qe, { data: {
					arrangement: c.arrangement || s.arrangement,
					previous_selection: c.previous_selection,
					selection: c.selection || s.selection
				} })
			] }),
			c.assembly && /* @__PURE__ */ I("details", { children: [
				/* @__PURE__ */ I("summary", { children: "核对实际消息顺序与来源" }),
				(c.assembly.messages || []).map((e, t) => /* @__PURE__ */ I("details", { children: [
					/* @__PURE__ */ I("summary", { children: [
						t + 1,
						". ",
						e.role,
						" · ",
						e.slot || "正文"
					] }),
					/* @__PURE__ */ I("pre", { children: $(e.content) }),
					e.sources?.length > 0 && /* @__PURE__ */ I("small", { children: e.sources.map((e) => e?.name || e?.filename || e?.kind || (typeof e == "string" ? e : "")).filter(Boolean).join("、") })
				] }, t)),
				/* @__PURE__ */ I(qe, { data: {
					sources: c.assembly.sources,
					macro_replacements: c.assembly.macro_replacements,
					parameters: c.assembly.parameters
				} })
			] }),
			/* @__PURE__ */ I("div", {
				className: "st-actions",
				children: [/* @__PURE__ */ I("button", {
					type: "button",
					className: "button primary",
					disabled: n || !p,
					onClick: () => t.applyArrangement(a),
					children: s.operation === "adopt" ? "接续这些材料" : s.director_request_id ? "用导演这次的建议" : "用这个设置"
				}), /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					disabled: n,
					onClick: () => t.clearApplyPreview(),
					children: "先不接续"
				})]
			})
		]
	});
}
//#endregion
//#region src/sillytavern/TheaterSignposts.jsx
var $t = [
	{
		id: "door",
		label: "门后何物",
		backendKind: "遭遇定性"
	},
	{
		id: "odds",
		label: "偏门成败",
		backendKind: "行动结算"
	},
	{
		id: "visitor",
		label: "来者敌友",
		backendKind: "NPC初遇"
	}
];
function en(e) {
	return e?.quest_id || e?.line_id || e?.id || "";
}
function tn(e, t = []) {
	if (!e || e === "default") return null;
	let n = t.find((t) => t?.option_id === e);
	if (n?.provider_id) return {
		provider_id: String(n.provider_id),
		model: n.model ? String(n.model) : null
	};
	let r = String(e).indexOf("::");
	if (r > 0) {
		let t = e.slice(0, r).trim(), n = e.slice(r + 2).trim();
		return t ? {
			provider_id: t,
			model: n || null
		} : null;
	}
	return null;
}
function nn(e) {
	let t = e && typeof e == "object" ? e : {}, n = Array.isArray(t.items) ? t.items : [], r = t.sidequest && typeof t.sidequest == "object" ? t.sidequest : {}, i = Array.isArray(r.active) ? r.active.filter(Boolean) : r.active && typeof r.active == "object" ? [r.active] : [], a = Array.isArray(r.resolved) ? r.resolved.filter(Boolean) : [];
	return {
		items: n,
		sidequest: {
			standby: r.standby && typeof r.standby == "object" ? r.standby : null,
			active: i,
			resolved: a
		}
	};
}
function rn(e = []) {
	for (let t = e.length - 1; t >= 0; --t) {
		let n = String(e[t]?.text || "");
		if (!n) continue;
		let r = n.match(/<-([A-Z0-9_]+)->([\s\S]{1,420}?)(?:<-\/\1->|$)/i);
		if (r) {
			let e = r[1].toUpperCase(), t = r[2].split(/\r?\n/).map((e) => e.replace(/^[\s>*\-•]+/, "").trim()).filter((e) => e && !e.startsWith("<") && e.length <= 72).slice(0, 3);
			if (t.length > 0) return {
				head: `<-${e}-> · 现场刻度`,
				lines: t
			};
		}
	}
	return null;
}
function an({ view: e, state: t, controller: n, request: r }) {
	let i = e?.scope || null, a = i?.theater_id && i?.branch_id ? `${i.theater_id}:${i.branch_id}` : "", [o, s] = M(null), [c, l] = M(null), [u, d] = M(null), [f, p] = M(!0), [m, h] = M("default"), [g, _] = M(!1), [y, b] = M(""), [x, C] = M(""), [w, T] = M(null), [E, D] = M("door"), [k, A] = M(""), [N, P] = M(!1), [F, I] = M(null), [L, R] = M(!1), [z, B] = M(""), [V, H] = M(""), [U, ee] = M("small"), [W, te] = M(!0), [ne, G] = M(""), [K, re] = M({}), [ie, ae] = M({}), oe = j(0);
	S(() => {
		oe.current += 1, s(null), l(null), b(""), _(!1), C(""), T(null), A(""), P(!1), I(null), R(!1), B(""), H(""), G("");
	}, [a]);
	let se = v(async () => {
		if (typeof r != "function" || !i?.theater_id || !i?.branch_id) return;
		let e = ++oe.current, t = `?theater_id=${encodeURIComponent(i.theater_id)}&branch_id=${encodeURIComponent(i.branch_id)}`, [n, a] = await Promise.all([Promise.resolve(r(`/sillytavern/signposts/state${t}`)).catch(() => null), Promise.resolve(r(`/sillytavern/signposts/models${t}`)).catch(() => null)]);
		if (e !== oe.current) return;
		(n?.signposts || n?.items || n?.sidequest) && l(nn(n.signposts || n));
		let o = a?.model_choices || n?.model_choices;
		o && d(o), typeof a?.configured == "boolean" && p(a.configured);
	}, [
		r,
		i?.theater_id,
		i?.branch_id
	]);
	S(() => {
		e?.signposts && l(nn(e.signposts));
	}, [e?.signposts, e?.revision]), S(() => {
		a && typeof r == "function" && se();
	}, [
		a,
		e?.revision,
		se,
		r
	]);
	let q = v((e) => {
		b(""), s((n) => {
			let r = n === e ? null : e;
			if (r === "draw" && !N) {
				let e = String(t?.draft || "").trim();
				e && A(e);
			}
			return r && se(), r;
		});
	}, [
		N,
		t?.draft,
		se
	]), J = v(() => {
		s(null), b("");
	}, []);
	S(() => {
		o === "draw" && !N && A(String(t?.draft || ""));
	}, [
		o,
		N,
		t?.draft
	]);
	let Y = O(() => c || nn(e?.signposts), [c, e?.signposts]), X = O(() => Y.items.filter((e) => e && !e.consumed), [Y.items]), Z = Y.sidequest.standby, ce = Y.sidequest.active, le = Y.sidequest.resolved, ue = O(() => ({
		omen: X.filter((e) => e.kind === "omen").length,
		emergence: X.filter((e) => e.kind === "emergence").length,
		companion: X.filter((e) => e.kind === "companion").length,
		thread: ce.length,
		total: X.length + ce.length
	}), [X, ce]), de = Array.isArray(u?.options) ? u.options : [], fe = !f && de.length === 0 ? "未配置模型" : u?.default?.label ? `默认 · ${u.default.label}` : "默认路标模型", pe = tn(m, de), Q = v((e) => {
		e?.signposts ? l(nn(e.signposts)) : e?.items || e?.sidequest ? l(nn(e)) : se(), typeof n?.refresh == "function" && Promise.resolve(n.refresh()).catch(() => {});
	}, [n, se]);
	return {
		hasApi: typeof r == "function" && !!i?.theater_id,
		activeTray: o,
		openTray: q,
		closeTray: J,
		busy: g,
		error: y,
		setError: b,
		counts: ue,
		visibleItems: X,
		standbyThread: Z,
		activeThreads: ce,
		resolvedThreads: le,
		modelOptions: de,
		modelsConfigured: f,
		defaultModelLabel: fe,
		selectedModel: m,
		setSelectedModel: h,
		listenIntent: x,
		setListenIntent: C,
		lastOmen: w,
		castOmen: async () => {
			if (!g && typeof r == "function" && i?.theater_id) {
				_(!0), b("");
				try {
					let e = await r("/sillytavern/signposts/omen", {
						theater_id: i.theater_id,
						branch_id: i.branch_id,
						scope: i,
						intent: x.trim(),
						auto_import: !0,
						...pe ? { model_override: pe } : {}
					});
					T(e?.item || e), C(""), Q(e);
				} catch (e) {
					b(e?.message || "起象听风暂未完成，请检查模型连接后重试。");
				} finally {
					_(!1);
				}
			}
		},
		drawTab: E,
		setDrawTab: D,
		drawTrigger: k,
		setDrawTrigger: (e) => {
			P(!0), A(e);
		},
		lastEmergence: F,
		showHexDetail: L,
		setShowHexDetail: R,
		castEmergence: async () => {
			if (g || typeof r != "function" || !i?.theater_id) return;
			let e = $t.find((e) => e.id === E) || $t[0], n = (k || t?.draft || "").trim() || e.label;
			_(!0), b("");
			try {
				let t = await r("/sillytavern/signposts/emergence", {
					theater_id: i.theater_id,
					branch_id: i.branch_id,
					scope: i,
					kind: e.backendKind,
					label: e.label,
					trigger: n,
					auto_import: !0,
					...pe ? { model_override: pe } : {}
				});
				I(t?.item || t), R(!1), Q(t);
			} catch (e) {
				b(e?.message || "剧本外抽签暂未完成，请稍后重试。");
			} finally {
				_(!1);
			}
		},
		continueWithEmergence: async () => {
			if (!n) return;
			let e = $t.find((e) => e.id === E) || $t[0], r = String(t?.draft || "").trim(), i = k.trim() || F?.trigger || `${e.label}：按桌前抽签结果继续推进。`, a = r || i;
			!r && typeof n.setDraft == "function" && n.setDraft(a, !1), s(null), typeof n.submit == "function" ? await n.submit(!1) : typeof n.write == "function" && await n.write("continue", { text: a });
		},
		anchorHint: z,
		setAnchorHint: B,
		concernHint: V,
		setConcernHint: H,
		threadScale: U,
		setThreadScale: ee,
		useSymbolSeed: W,
		setUseSymbolSeed: te,
		generateSidequest: async () => {
			if (!g && typeof r == "function" && i?.theater_id) {
				_(!0), b("");
				try {
					let e = await r("/sillytavern/signposts/sidequest/generate", {
						theater_id: i.theater_id,
						branch_id: i.branch_id,
						scope: i,
						anchor_hint: z.trim(),
						concern_hint: V.trim(),
						scale: U,
						use_symbol_seed: W,
						...pe ? { model_override: pe } : {}
					});
					Q(e);
				} catch (e) {
					b(e?.message || "生成暗线候选暂未完成，请稍后重试。");
				} finally {
					_(!1);
				}
			}
		},
		confirmSidequest: async () => {
			let e = en(Z);
			if (e && !g && typeof r == "function" && i?.theater_id) {
				_(!0), b("");
				try {
					let t = await r("/sillytavern/signposts/sidequest/confirm", {
						theater_id: i.theater_id,
						branch_id: i.branch_id,
						scope: i,
						quest_id: e,
						line_id: e
					});
					Q(t), s(null);
				} catch (e) {
					b(e?.message || "埋入本卷失败，请稍后重试。");
				} finally {
					_(!1);
				}
			}
		},
		rerollSidequest: async () => {
			if (g || typeof r != "function" || !i?.theater_id) return;
			let e = en(Z);
			_(!0), b("");
			try {
				e && await Promise.resolve(r("/sillytavern/signposts/sidequest/dismiss", {
					theater_id: i.theater_id,
					branch_id: i.branch_id,
					scope: i,
					quest_id: e,
					line_id: e
				})).catch(() => null);
				let t = await r("/sillytavern/signposts/sidequest/generate", {
					theater_id: i.theater_id,
					branch_id: i.branch_id,
					scope: i,
					anchor_hint: z.trim(),
					concern_hint: V.trim(),
					scale: U,
					use_symbol_seed: W,
					...pe ? { model_override: pe } : {}
				});
				Q(t);
			} catch (e) {
				b(e?.message || "换一条暗线候选失败，请稍后重试。");
			} finally {
				_(!1);
			}
		},
		togglePin: async (e) => {
			let t = e?.id || e?.item_id;
			if (t && !g && typeof r == "function" && i?.theater_id) {
				_(!0), b("");
				try {
					let n = await r("/sillytavern/signposts/item/pin", {
						theater_id: i.theater_id,
						branch_id: i.branch_id,
						scope: i,
						item_id: t,
						id: t,
						pinned: !e.pinned
					});
					Q(n);
				} catch (e) {
					b(e?.message || "更新钉住状态未完成。");
				} finally {
					_(!1);
				}
			}
		},
		removeItem: async (e) => {
			let t = e?.id || e?.item_id;
			if (t && !g && typeof r == "function" && i?.theater_id) {
				_(!0), b("");
				try {
					let e = await r("/sillytavern/signposts/item/remove", {
						theater_id: i.theater_id,
						branch_id: i.branch_id,
						scope: i,
						item_id: t,
						id: t
					});
					Q(e);
				} catch (e) {
					b(e?.message || "撤下路标未完成。");
				} finally {
					_(!1);
				}
			}
		},
		resolvingId: ne,
		setResolvingId: G,
		outcomeNotes: K,
		setOutcomeNotes: re,
		revealedDossiers: ie,
		resolveAndRevealThread: async (e) => {
			let t = en(e);
			if (t && !g && typeof r == "function" && i?.theater_id) {
				_(!0), b("");
				try {
					let e = String(K[t] || "").trim(), n = await r("/sillytavern/signposts/sidequest/resolve", {
						theater_id: i.theater_id,
						branch_id: i.branch_id,
						scope: i,
						quest_id: t,
						line_id: t,
						resolution_kind: "completed",
						outcome_summary: e,
						reveal: !0
					}), a = n?.truth_dossier || n?.quest?.truth_dossier || null;
					if (a) Q(n);
					else {
						let e = await Promise.resolve(r("/sillytavern/signposts/sidequest/reveal", {
							theater_id: i.theater_id,
							branch_id: i.branch_id,
							scope: i,
							quest_id: t,
							line_id: t
						})).catch(() => null);
						a = e?.truth_dossier || e?.quest?.truth_dossier || null, e?.signposts ? Q(e) : Q(n);
					}
					a && ae((e) => ({
						...e,
						[t]: a
					})), G("");
				} catch (e) {
					b(e?.message || "结案翻牌暂未完成，请稍后重试。");
				} finally {
					_(!1);
				}
			}
		},
		revealResolvedThread: async (e) => {
			let t = en(e);
			if (t && !g && typeof r == "function" && i?.theater_id) {
				_(!0), b("");
				try {
					let e = await r("/sillytavern/signposts/sidequest/reveal", {
						theater_id: i.theater_id,
						branch_id: i.branch_id,
						scope: i,
						quest_id: t,
						line_id: t
					}), n = e?.truth_dossier || e?.quest?.truth_dossier || null;
					n && ae((e) => ({
						...e,
						[t]: n
					})), Q(e);
				} catch (e) {
					b(e?.message || "翻看底牌暂未完成。");
				} finally {
					_(!1);
				}
			}
		},
		refreshSignposts: se
	};
}
function on({ view: e, onOpenDrawer: t, onImport: n }) {
	return /* @__PURE__ */ I("div", {
		className: "st-empty st-empty-epigraph",
		children: [
			/* @__PURE__ */ I("div", {
				className: "st-epigraph-maxim",
				"aria-label": "空卷四行指路铭",
				children: [
					/* @__PURE__ */ I("p", { children: "一页尚白，墨线未定。" }),
					/* @__PURE__ */ I("p", { children: "可择旧卷接续前尘，或于下方直接落笔开篇；" }),
					/* @__PURE__ */ I("p", { children: "若欲先探四下动静，可启底栏「听风声 · 抽签 · 埋暗线」，" }),
					/* @__PURE__ */ I("p", { children: "亦可在右侧唤出「同伴的回应」，听祂此际留话。" })
				]
			}),
			/* @__PURE__ */ I("h2", { children: "还没有正文" }),
			/* @__PURE__ */ I("p", { children: e?.selection ? "设置已经沿用；这里还没有正文，可以直接在下面写第一段。" : "选好聊天范围后，这里会显示原来的消息；也可以直接在下面写第一段。" }),
			/* @__PURE__ */ I("div", {
				className: "st-actions",
				children: [!e?.selection && /* @__PURE__ */ I("button", {
					type: "button",
					className: "button",
					onClick: () => t?.("adopt"),
					children: "去选接续范围"
				}), n && /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					onClick: n,
					children: "导入聊天记录"
				})]
			})
		]
	});
}
function sn(e, t = "") {
	if (!e || typeof e != "object") return null;
	let n = typeof e.npc_knowledge == "string" ? e.npc_knowledge.trim() : Array.isArray(e.npc_knowledge) ? e.npc_knowledge.map((e) => {
		if (!e) return "";
		if (typeof e == "string") return e.trim();
		if (typeof e != "object") return "";
		let t = [e.name, e.role].map((e) => String(e || "").trim()).filter(Boolean), n = t.length === 2 ? `${t[0]}（${t[1]}）` : t[0] || "", r = [
			e.wants ? `所求：${e.wants}` : "",
			e.knows ? `知情：${e.knows}` : "",
			e.hides ? `隐瞒：${e.hides}` : "",
			e.surface_posture ? `表面：${e.surface_posture}` : ""
		].filter(Boolean).join("；");
		return n && r ? `${n} — ${r}` : n || r;
	}).filter(Boolean).join(" ｜ ") : "", r = typeof e.evidence_triggers == "string" ? e.evidence_triggers.trim() ? [e.evidence_triggers.trim()] : [] : Array.isArray(e.evidence_triggers) ? e.evidence_triggers.map((e) => e ? typeof e == "string" ? e.trim() : typeof e == "object" ? [
		e.clue,
		e.location_or_object ? `位于${e.location_or_object}` : "",
		e.reach_condition ? `条件：${e.reach_condition}` : "",
		e.reveals ? `揭示：${e.reveals}` : ""
	].map((e) => String(e || "").trim()).filter(Boolean).join(" · ") : "" : "").filter(Boolean) : [], i = typeof e.conditional_outcomes == "string" ? e.conditional_outcomes.trim() ? [e.conditional_outcomes.trim()] : [] : Array.isArray(e.conditional_outcomes) ? e.conditional_outcomes.map((e) => String(e || "").trim()).filter(Boolean) : [];
	return /* @__PURE__ */ I("div", {
		className: "sp-dossier-box",
		"aria-label": "已翻开的幕后底牌",
		children: [
			t && /* @__PURE__ */ I("p", {
				className: "sp-dossier-line",
				children: [/* @__PURE__ */ I("strong", { children: "结案摘要：" }), t]
			}),
			e.theme_core && /* @__PURE__ */ I("p", {
				className: "sp-dossier-line",
				children: [/* @__PURE__ */ I("strong", { children: "真相核心：" }), e.theme_core]
			}),
			e.real_causality && /* @__PURE__ */ I("p", {
				className: "sp-dossier-line",
				children: [/* @__PURE__ */ I("strong", { children: "幕后因果：" }), e.real_causality]
			}),
			n && /* @__PURE__ */ I("p", {
				className: "sp-dossier-line",
				children: [/* @__PURE__ */ I("strong", { children: "知情边界：" }), n]
			}),
			r.length > 0 && /* @__PURE__ */ I("p", {
				className: "sp-dossier-line",
				children: [/* @__PURE__ */ I("strong", { children: "证据钩子：" }), r.join("；")]
			}),
			i.length > 0 && /* @__PURE__ */ I("p", {
				className: "sp-dossier-line",
				children: [/* @__PURE__ */ I("strong", { children: "走向分支：" }), i.join("；")]
			}),
			e.completion_criteria && /* @__PURE__ */ I("p", {
				className: "sp-dossier-line",
				children: [/* @__PURE__ */ I("strong", { children: "收束判据：" }), e.completion_criteria]
			})
		]
	});
}
function cn(e) {
	if (!e) return "";
	if (typeof e == "string") return e.trim();
	if (typeof e == "object") {
		let t = [
			e.类型,
			e.结算,
			e.态度
		].map((e) => String(e || "").trim()).filter((e) => e && e !== "—"), n = String(e.基调 || "").trim();
		if (t.length && n && n !== "—") return `【${t.join(" · ")}】${n}`;
		if (t.length) return `【${t.join(" · ")}】`;
		if (n && n !== "—") return n;
	}
	return "";
}
function ln({ view: e, signpostsCtrl: t }) {
	if (!e || !t) return null;
	let { counts: n, visibleItems: i, activeThreads: a, resolvedThreads: o, busy: s, togglePin: c, removeItem: l, resolvingId: u, setResolvingId: d, outcomeNotes: f, setOutcomeNotes: p, revealedDossiers: m, resolveAndRevealThread: h, revealResolvedThread: g, openTray: _ } = t, v = rn(e.messages || []), y = String(n.total || 0).padStart(2, "0");
	return /* @__PURE__ */ I("aside", {
		className: "a-marginalia-col",
		id: "marginalia-col",
		"aria-label": "观测台刻度与桌前路标账册",
		children: [
			/* @__PURE__ */ I("div", {
				className: "a-marg-witness",
				children: ["MERIDIAN FOLIO · IV · #", String(e.message_total || 0).padStart(3, "0")]
			}),
			v && /* @__PURE__ */ I("section", {
				className: "a-tower-mod",
				"aria-label": "观测台状态栏",
				children: [/* @__PURE__ */ I("div", {
					className: "a-tower-mod-head",
					children: v.head
				}), /* @__PURE__ */ I("ul", {
					className: "a-tower-mod-list",
					children: v.lines.map((e, t) => /* @__PURE__ */ I("li", { children: e }, t))
				})]
			}),
			/* @__PURE__ */ I("section", {
				className: "a-signposts-ledger",
				"aria-label": "SIGNPOSTS 桌前路标",
				children: [/* @__PURE__ */ I("header", {
					className: "sp-ledger-head",
					children: [/* @__PURE__ */ I("span", {
						className: "sp-ledger-title",
						children: "SIGNPOSTS · 桌前路标"
					}), /* @__PURE__ */ I("span", {
						className: "sp-ledger-meta",
						children: [y, " 在案 · 随本分支"]
					})]
				}), /* @__PURE__ */ I("div", {
					className: "sp-ledger-list",
					children: [
						i.map((e) => {
							let t = e.id || e.item_id, n = e.kind || "omen", i = n === "emergence" ? `抽签 · ${e.label || e.kind_label || "剧本外"}` : n === "companion" ? "同伴" : "风声", a = e.pinned ? "已钉常驻" : "本拍待消", o = e.summary || e.omen || e.prose || e.prompt_wants || "", u = cn(e.locked) || e.title || "";
							return /* @__PURE__ */ I("article", {
								className: `sp-item${e.pinned ? " is-pinned" : ""}`,
								"data-sp-kind": n === "emergence" ? "draw" : n === "companion" ? "companion" : "wind",
								children: [/* @__PURE__ */ I("div", {
									className: "sp-item-top",
									children: [/* @__PURE__ */ I("span", {
										className: "sp-kind-tag",
										children: [
											i,
											" · ",
											e.pinned && /* @__PURE__ */ I("span", {
												className: "sp-pin-mark",
												"aria-hidden": "true"
											}),
											n === "emergence" && !e.pinned ? "已锁定" : a
										]
									}), /* @__PURE__ */ I("span", {
										className: "sp-item-actions",
										children: [
											/* @__PURE__ */ I("button", {
												type: "button",
												className: "sp-inline-latch",
												disabled: s,
												onClick: () => void c(e),
												children: e.pinned ? "取消钉住" : "钉住"
											}),
											/* @__PURE__ */ I("span", {
												className: "sp-dot",
												children: "·"
											}),
											/* @__PURE__ */ I("button", {
												type: "button",
												className: "sp-inline-latch",
												disabled: s,
												onClick: () => void l(e),
												children: "撤 ×"
											})
										]
									})]
								}), /* @__PURE__ */ I("p", {
									className: `sp-item-body${n === "emergence" ? "" : " sp-italic"}`,
									children: [u ? /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("strong", { children: u }), o ? ` — ${o}` : ""] }) : o || "已挂在桌前备忘。", e.hook ? /* @__PURE__ */ I("em", { children: ` 钩子：${e.hook}` }) : null]
								})]
							}, t);
						}),
						a.map((e) => {
							let t = en(e), n = e.scale === "medium" ? "5–6 场" : "2–3 场", r = u === t;
							return /* @__PURE__ */ I("article", {
								className: "sp-item is-sealed",
								"data-sp-kind": "thread",
								children: [
									/* @__PURE__ */ I("div", {
										className: "sp-item-top",
										children: /* @__PURE__ */ I("span", {
											className: "sp-kind-tag",
											children: [
												"暗线 · ",
												/* @__PURE__ */ I("span", {
													className: "sp-clasp-mark",
													"aria-hidden": "true"
												}),
												"盖牌进行中（",
												n,
												"）"
											]
										})
									}),
									/* @__PURE__ */ I("p", {
										className: "sp-item-body",
										children: [
											/* @__PURE__ */ I("strong", { children: [
												"《",
												e.title || "未命名暗线",
												"》"
											] }),
											e.surface_summary ? ` — 表面线索：${e.surface_summary}` : "",
											e.entry_hook ? `（切口：${e.entry_hook}）` : "",
											/* @__PURE__ */ I("em", {
												className: "sp-sealed-note",
												children: "(幕后真实因果已同步演员 · 向你盖牌保密)"
											})
										]
									}),
									r ? /* @__PURE__ */ I("div", {
										className: "sp-resolve-inline",
										children: [/* @__PURE__ */ I("label", {
											className: "linear-input-ruler",
											children: [/* @__PURE__ */ I("span", {
												className: "ruler-k",
												children: "结案备注 ｜"
											}), /* @__PURE__ */ I("input", {
												type: "text",
												value: f[t] || "",
												placeholder: "可选：写一句如何收束，留空亦可直接翻牌",
												"aria-label": "暗线结案收束摘要",
												onChange: (e) => p((n) => ({
													...n,
													[t]: e.target.value
												}))
											})]
										}), /* @__PURE__ */ I("div", {
											className: "sp-resolve-actions",
											children: [/* @__PURE__ */ I("button", {
												type: "button",
												className: "stone-clasp-sm is-strong",
												disabled: s,
												onClick: () => void h(e),
												children: s ? "翻牌中…" : "［确认结案翻牌 ▸］"
											}), /* @__PURE__ */ I("button", {
												type: "button",
												className: "sp-inline-latch",
												disabled: s,
												onClick: () => d(""),
												children: "取消"
											})]
										})]
									}) : /* @__PURE__ */ I("div", {
										className: "sp-item-foot",
										children: /* @__PURE__ */ I("button", {
											type: "button",
											className: "stone-clasp-sm",
											disabled: s,
											onClick: () => d(t),
											children: "［结案翻牌 ▸］"
										})
									})
								]
							}, t);
						}),
						o.slice(-2).reverse().map((e) => {
							let t = en(e), n = e.truth_dossier || m[t] || null;
							return /* @__PURE__ */ I("article", {
								className: "sp-item is-unveiled",
								"data-sp-kind": "thread",
								children: [
									/* @__PURE__ */ I("div", {
										className: "sp-item-top",
										children: /* @__PURE__ */ I("span", {
											className: "sp-kind-tag",
											children: "暗线 · 已结案翻牌"
										})
									}),
									/* @__PURE__ */ I("p", {
										className: "sp-item-body",
										children: /* @__PURE__ */ I("strong", { children: [
											"《",
											e.title || "已结案暗线",
											"》"
										] })
									}),
									n ? sn(n, e.outcome_summary) : /* @__PURE__ */ I("div", {
										className: "sp-item-foot",
										children: /* @__PURE__ */ I("button", {
											type: "button",
											className: "stone-clasp-sm",
											disabled: s,
											onClick: () => void g(e),
											children: "［翻看幕后底牌 ▸］"
										})
									})
								]
							}, `done-${t}`);
						}),
						i.length === 0 && a.length === 0 && o.length === 0 && /* @__PURE__ */ I("div", {
							className: "sp-empty-hint",
							children: [/* @__PURE__ */ I("p", {
								className: "sp-italic",
								children: "桌前暂无在案路标。可点下方三枚路标栓，或由右侧「同伴的回应」挂入本分支。"
							}), /* @__PURE__ */ I("div", {
								className: "sp-empty-shortcuts",
								children: [
									/* @__PURE__ */ I("button", {
										type: "button",
										className: "sp-inline-latch",
										onClick: () => _("listen"),
										children: "听风声"
									}),
									/* @__PURE__ */ I("span", {
										className: "sp-dot",
										children: "·"
									}),
									/* @__PURE__ */ I("button", {
										type: "button",
										className: "sp-inline-latch",
										onClick: () => _("draw"),
										children: "剧本外抽签"
									}),
									/* @__PURE__ */ I("span", {
										className: "sp-dot",
										children: "·"
									}),
									/* @__PURE__ */ I("button", {
										type: "button",
										className: "sp-inline-latch",
										onClick: () => _("thread"),
										children: "埋暗线"
									})
								]
							})]
						})
					]
				})]
			})
		]
	});
}
function un({ signpostsCtrl: e }) {
	let t = e?.activeTray || null, n = e?.counts || {
		omen: 0,
		emergence: 0,
		thread: 0
	}, r = e?.openTray || (() => {});
	return /* @__PURE__ */ I("div", {
		className: "a-signpost-latches",
		role: "group",
		"aria-label": "落笔座副基线路标器",
		children: [
			/* @__PURE__ */ I("button", {
				type: "button",
				className: `sp-dock-latch${t === "listen" ? " is-active" : ""}`,
				"aria-expanded": t === "listen",
				"aria-controls": "signpost-tray",
				onClick: () => r("listen"),
				children: [
					/* @__PURE__ */ I("span", {
						className: "latch-rhomb",
						"aria-hidden": "true",
						children: "◇"
					}),
					/* @__PURE__ */ I("span", { children: "听风声" }),
					n.omen > 0 && /* @__PURE__ */ I("span", {
						className: "sp-latch-num",
						children: [" · ", String(n.omen).padStart(2, "0")]
					})
				]
			}),
			/* @__PURE__ */ I("span", {
				className: "sp-latch-sep",
				"aria-hidden": "true",
				children: "│"
			}),
			/* @__PURE__ */ I("button", {
				type: "button",
				className: `sp-dock-latch${t === "draw" ? " is-active" : ""}`,
				"aria-expanded": t === "draw",
				"aria-controls": "signpost-tray",
				onClick: () => r("draw"),
				children: [
					/* @__PURE__ */ I("span", {
						className: "latch-rhomb",
						"aria-hidden": "true",
						children: "◇"
					}),
					/* @__PURE__ */ I("span", { children: "剧本外抽签" }),
					n.emergence > 0 && /* @__PURE__ */ I("span", {
						className: "sp-latch-num",
						children: [" · ", String(n.emergence).padStart(2, "0")]
					})
				]
			}),
			/* @__PURE__ */ I("span", {
				className: "sp-latch-sep",
				"aria-hidden": "true",
				children: "│"
			}),
			/* @__PURE__ */ I("button", {
				type: "button",
				className: `sp-dock-latch${t === "thread" ? " is-active" : ""}`,
				"aria-expanded": t === "thread",
				"aria-controls": "signpost-tray",
				onClick: () => r("thread"),
				children: [
					/* @__PURE__ */ I("span", {
						className: "latch-rhomb",
						"aria-hidden": "true",
						children: "◇"
					}),
					/* @__PURE__ */ I("span", { children: "埋暗线" }),
					n.thread > 0 && /* @__PURE__ */ I("span", {
						className: "sp-latch-num",
						children: [" · ", String(n.thread).padStart(2, "0")]
					})
				]
			})
		]
	});
}
function dn({ signpostsCtrl: t, onOpenSettings: n }) {
	if (!t) return null;
	let { activeTray: i, openTray: a, closeTray: o, busy: s, error: c, visibleItems: l, standbyThread: u, modelOptions: d, modelsConfigured: f, defaultModelLabel: p, selectedModel: m, setSelectedModel: h, listenIntent: g, setListenIntent: _, lastOmen: v, castOmen: y, drawTab: b, setDrawTab: x, drawTrigger: S, setDrawTrigger: C, lastEmergence: w, showHexDetail: T, setShowHexDetail: E, castEmergence: D, continueWithEmergence: O, anchorHint: k, setAnchorHint: A, concernHint: j, setConcernHint: M, threadScale: N, setThreadScale: P, useSymbolSeed: F, setUseSymbolSeed: L, generateSidequest: R, confirmSidequest: z, rerollSidequest: B } = t, V = v || l.findLast((e) => e.kind === "omen") || null, H = w || l.findLast((e) => e.kind === "emergence") || null;
	return /* @__PURE__ */ I("section", {
		className: `signpost-tray${i ? " is-open" : ""}`,
		id: "signpost-tray",
		"aria-label": "双桌路标薄铜版刻度匣",
		hidden: !i,
		children: [
			/* @__PURE__ */ I("div", {
				className: "st-tray-hatch-skirt",
				"aria-hidden": "true"
			}),
			/* @__PURE__ */ I("svg", {
				className: "st-tray-corners",
				viewBox: "0 0 800 184",
				preserveAspectRatio: "none",
				fill: "none",
				"aria-hidden": "true",
				children: [/* @__PURE__ */ I("path", {
					d: "M4 18 V4 H18 M7 14 V7 H14",
					stroke: "var(--axis-ink)",
					strokeWidth: "1.1",
					vectorEffect: "non-scaling-stroke"
				}), /* @__PURE__ */ I("path", {
					d: "M782 4 H796 V18 M786 7 H793 V14",
					stroke: "var(--axis-ink)",
					strokeWidth: "1.1",
					vectorEffect: "non-scaling-stroke"
				})]
			}),
			/* @__PURE__ */ I("header", {
				className: "st-tray-head",
				children: [/* @__PURE__ */ I("div", {
					className: "vernier-scale st-tray-tabs",
					role: "tablist",
					"aria-label": "路标刻度匣模式切换",
					children: [
						/* @__PURE__ */ I("button", {
							type: "button",
							role: "tab",
							"aria-selected": i === "listen",
							className: `v-node${i === "listen" ? " is-active" : ""}`,
							onClick: () => a("listen"),
							children: [i === "listen" && /* @__PURE__ */ I("span", {
								className: "vernier-pin",
								"aria-hidden": "true"
							}), "听风声"]
						}),
						/* @__PURE__ */ I("span", {
							className: "v-rail",
							"aria-hidden": "true"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							role: "tab",
							"aria-selected": i === "draw",
							className: `v-node${i === "draw" ? " is-active" : ""}`,
							onClick: () => a("draw"),
							children: [i === "draw" && /* @__PURE__ */ I("span", {
								className: "vernier-pin",
								"aria-hidden": "true"
							}), "剧本外抽签"]
						}),
						/* @__PURE__ */ I("span", {
							className: "v-rail",
							"aria-hidden": "true"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							role: "tab",
							"aria-selected": i === "thread",
							className: `v-node${i === "thread" ? " is-active" : ""}`,
							onClick: () => a("thread"),
							children: [i === "thread" && /* @__PURE__ */ I("span", {
								className: "vernier-pin",
								"aria-hidden": "true"
							}), "埋暗线"]
						})
					]
				}), /* @__PURE__ */ I("div", {
					className: "st-tray-meta",
					children: [
						/* @__PURE__ */ I("label", {
							className: "st-tray-model-label",
							children: [/* @__PURE__ */ I("span", {
								className: "sr-only",
								children: "选择路标推演模型"
							}), /* @__PURE__ */ I("select", {
								className: "st-tray-model-select",
								"aria-label": "路标推演模型",
								value: m,
								disabled: s,
								onChange: (e) => h(e.target.value),
								children: [/* @__PURE__ */ I("option", {
									value: "default",
									children: p
								}), d.map((e) => /* @__PURE__ */ I("option", {
									value: e.option_id,
									children: e.label
								}, e.option_id))]
							})]
						}),
						!f && n && /* @__PURE__ */ I("button", {
							type: "button",
							className: "sp-inline-latch",
							onClick: () => n(),
							children: "去连模型"
						}),
						/* @__PURE__ */ I("span", {
							className: "st-tray-sep",
							"aria-hidden": "true",
							children: "│"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "st-tray-close",
							onClick: o,
							children: "收起 ▾"
						})
					]
				})]
			}),
			c && /* @__PURE__ */ I("p", {
				className: "st-tray-error",
				role: "alert",
				children: c
			}),
			i === "listen" && /* @__PURE__ */ I("div", {
				className: "st-tray-pane",
				"data-pane": "listen",
				children: [
					/* @__PURE__ */ I("p", {
						className: "st-tray-epigraph",
						children: "「给眼前留一道门缝：起一组象，看看周围有什么异动（不直接推进正文）」"
					}),
					/* @__PURE__ */ I("div", {
						className: "st-tray-row",
						children: /* @__PURE__ */ I("label", {
							className: "linear-input-ruler st-flex-1",
							children: [
								/* @__PURE__ */ I("span", {
									className: "ruler-k",
									children: "听风焦点 ｜"
								}),
								/* @__PURE__ */ I("input", {
									type: "text",
									value: g,
									disabled: s,
									placeholder: "写下想留意的方位或动静；留空则随全场起象…",
									"aria-label": "听风声关注方位",
									onChange: (e) => _(e.target.value),
									onKeyDown: (e) => {
										e.key === "Enter" && (e.preventDefault(), y());
									}
								}),
								/* @__PURE__ */ I("span", {
									className: "ruler-meta",
									children: "留空则随全场起象"
								})
							]
						})
					}),
					V && /* @__PURE__ */ I("div", {
						className: "st-tray-receipt",
						children: [/* @__PURE__ */ I("div", {
							className: "st-receipt-head",
							children: [/* @__PURE__ */ I("span", { children: [/* @__PURE__ */ I("strong", { children: "最近风声回执" }), V.sign || V.title ? ` · ${V.sign || V.title}` : ""] }), /* @__PURE__ */ I("span", {
								className: "st-receipt-code",
								children: [
									"[",
									V.pinned ? "已钉住常驻" : "本拍待消 · 可钉住常驻",
									"]"
								]
							})]
						}), /* @__PURE__ */ I("p", {
							className: "st-receipt-body sp-italic",
							children: [
								"「",
								V.summary || V.omen || V.prose || "",
								"」"
							]
						})]
					}),
					/* @__PURE__ */ I("div", {
						className: "st-tray-foot",
						children: [/* @__PURE__ */ I("span", {
							className: "st-foot-hint",
							children: "落成风声将写入右栏「SIGNPOSTS · 本拍待消」，不改写当前正文分支"
						}), /* @__PURE__ */ I("div", {
							className: "st-clasp-group",
							children: /* @__PURE__ */ I("button", {
								type: "button",
								className: "stone-clasp-btn is-strong",
								disabled: s,
								onClick: () => void y(),
								children: s ? "起象听风中…" : "［ 起象听风 ］"
							})
						})]
					})
				]
			}),
			i === "draw" && /* @__PURE__ */ I("div", {
				className: "st-tray-pane",
				"data-pane": "draw",
				children: [
					/* @__PURE__ */ I("p", {
						className: "st-tray-epigraph",
						children: "「剧本没写到的野路子：先用真随机锁死走向，再交演员落笔」"
					}),
					/* @__PURE__ */ I("div", {
						className: "st-tray-row st-draw-controls",
						children: [/* @__PURE__ */ I("div", {
							className: "vernier-scale",
							role: "group",
							"aria-label": "抽签类目游标尺",
							children: $t.map((t, n) => /* @__PURE__ */ I(e.Fragment, { children: [n > 0 && /* @__PURE__ */ I("span", {
								className: "v-rail",
								"aria-hidden": "true"
							}), /* @__PURE__ */ I("button", {
								type: "button",
								className: `v-node${b === t.id ? " is-active" : ""}`,
								"aria-pressed": b === t.id,
								onClick: () => x(t.id),
								children: [b === t.id && /* @__PURE__ */ I("span", {
									className: "vernier-pin",
									"aria-hidden": "true"
								}), t.label]
							})] }, t.id))
						}), /* @__PURE__ */ I("label", {
							className: "linear-input-ruler st-flex-1",
							children: [/* @__PURE__ */ I("span", {
								className: "ruler-k",
								children: "草稿联动 ｜"
							}), /* @__PURE__ */ I("input", {
								type: "text",
								value: S,
								disabled: s,
								placeholder: "自动带入当前草稿，也可直接写下要检定的行动…",
								"aria-label": "自动联动草稿底线槽",
								onChange: (e) => C(e.target.value),
								onKeyDown: (e) => {
									e.key === "Enter" && (e.preventDefault(), D());
								}
							})]
						})]
					}),
					H && /* @__PURE__ */ I("div", {
						className: "st-tray-receipt",
						children: [
							/* @__PURE__ */ I("div", {
								className: "st-receipt-head",
								children: [/* @__PURE__ */ I("span", { children: /* @__PURE__ */ I("strong", { children: ["走向锁定：", cn(H.locked) || H.title || "真随机已定"] }) }), H.symbols_fold && /* @__PURE__ */ I("button", {
									type: "button",
									className: "st-hex-toggle",
									onClick: () => E((e) => !e),
									children: T ? "▾ 收起符号记录" : "▸ 查看所起符号记录"
								})]
							}),
							/* @__PURE__ */ I("p", {
								className: "st-receipt-body",
								children: [H.summary || H.prose || "", H.hook ? /* @__PURE__ */ I("em", { children: ` 张力钩子：${H.hook}` }) : null]
							}),
							T && H.symbols_fold && /* @__PURE__ */ I("p", {
								className: "st-receipt-fold",
								children: H.symbols_fold
							})
						]
					}),
					/* @__PURE__ */ I("div", {
						className: "st-tray-foot",
						children: [/* @__PURE__ */ I("span", {
							className: "st-foot-hint",
							children: H ? "真随机结果已锁定：可仅挂右栏备忘，或携此结果交演员直接续写" : "先抽取一组真随机结果锁定走向，再决定仅挂桌或立即续写"
						}), /* @__PURE__ */ I("div", {
							className: "st-clasp-group",
							children: [/* @__PURE__ */ I("button", {
								type: "button",
								className: `stone-clasp-btn${H ? "" : " is-strong"}`,
								disabled: s,
								onClick: () => void D(),
								children: s ? "起签中…" : H ? "［ 重抽一签 ］" : "［ 起签定局 ］"
							}), H && /* @__PURE__ */ I(r, { children: [
								/* @__PURE__ */ I("span", {
									className: "clasp-divider",
									children: "｜"
								}),
								/* @__PURE__ */ I("button", {
									type: "button",
									className: "stone-clasp-btn",
									disabled: s,
									onClick: o,
									children: "［ 仅挂上桌 ］"
								}),
								/* @__PURE__ */ I("span", {
									className: "clasp-divider",
									children: "｜"
								}),
								/* @__PURE__ */ I("button", {
									type: "button",
									className: "stone-clasp-btn is-strong",
									disabled: s,
									onClick: () => void O(),
									children: "［ 按此直接续写 ▸ ］"
								})
							] })]
						})]
					})
				]
			}),
			i === "thread" && /* @__PURE__ */ I("div", {
				className: "st-tray-pane",
				"data-pane": "thread",
				children: [
					/* @__PURE__ */ I("p", {
						className: "st-tray-epigraph",
						children: "「衍生 2–6 场盖牌悬案：幕后向演员透底防穿帮，向你盖牌保密至结案翻牌」"
					}),
					/* @__PURE__ */ I("div", {
						className: "st-tray-row st-thread-inputs",
						children: [/* @__PURE__ */ I("label", {
							className: "linear-input-ruler st-flex-1",
							children: [/* @__PURE__ */ I("span", {
								className: "ruler-k",
								children: "现场锚点 ｜"
							}), /* @__PURE__ */ I("input", {
								type: "text",
								value: k,
								disabled: s,
								placeholder: "可选：眼前的异常器物、地点或人物…",
								"aria-label": "暗线现场锚点",
								onChange: (e) => A(e.target.value)
							})]
						}), /* @__PURE__ */ I("label", {
							className: "linear-input-ruler st-flex-1",
							children: [/* @__PURE__ */ I("span", {
								className: "ruler-k",
								children: "暗中关切 ｜"
							}), /* @__PURE__ */ I("input", {
								type: "text",
								value: j,
								disabled: s,
								placeholder: "可选：想探究的疑点方向…",
								"aria-label": "暗线关切方向",
								onChange: (e) => M(e.target.value)
							})]
						})]
					}),
					/* @__PURE__ */ I("div", {
						className: "st-tray-row st-thread-scale-row",
						children: [/* @__PURE__ */ I("div", {
							className: "vernier-scale",
							role: "group",
							"aria-label": "暗线篇幅规模游标",
							children: [
								/* @__PURE__ */ I("span", {
									className: "v-label",
									children: "规模："
								}),
								/* @__PURE__ */ I("button", {
									type: "button",
									className: `v-node${N === "small" ? " is-active" : ""}`,
									"aria-pressed": N === "small",
									onClick: () => P("small"),
									children: [N === "small" && /* @__PURE__ */ I("span", {
										className: "vernier-pin",
										"aria-hidden": "true"
									}), "短篇 2–3 场"]
								}),
								/* @__PURE__ */ I("span", {
									className: "v-rail",
									"aria-hidden": "true"
								}),
								/* @__PURE__ */ I("button", {
									type: "button",
									className: `v-node${N === "medium" ? " is-active" : ""}`,
									"aria-pressed": N === "medium",
									onClick: () => P("medium"),
									children: [N === "medium" && /* @__PURE__ */ I("span", {
										className: "vernier-pin",
										"aria-hidden": "true"
									}), "中篇 5–6 场"]
								})
							]
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "st-seed-clasp",
							role: "checkbox",
							"aria-checked": F,
							onClick: () => L((e) => !e),
							children: [/* @__PURE__ */ I("span", {
								className: "sq-clasp",
								"aria-hidden": "true"
							}), "附符号种子定调"]
						})]
					}),
					u && /* @__PURE__ */ I("div", {
						className: "st-tray-receipt is-sealed-receipt",
						children: [/* @__PURE__ */ I("div", {
							className: "st-receipt-head",
							children: [/* @__PURE__ */ I("span", { children: /* @__PURE__ */ I("strong", { children: [
								"候选盖牌回执 · 《",
								u.title || "待定暗线",
								"》"
							] }) }), /* @__PURE__ */ I("span", {
								className: "st-sealed-code",
								children: "[SEALED · 结案翻牌前隐藏]"
							})]
						}), /* @__PURE__ */ I("p", {
							className: "st-receipt-body",
							children: [
								"入口表面线索：",
								u.surface_summary || u.entry_hook || "已生成表面切口。",
								/* @__PURE__ */ I("em", { children: " 幕后档案：真实因果、知情边界与终局条件已封存，仅后台同步演员防穿帮。" })
							]
						})]
					}),
					/* @__PURE__ */ I("div", {
						className: "st-tray-foot",
						children: [/* @__PURE__ */ I("span", {
							className: "st-foot-hint",
							children: "埋入后常驻右栏「桌前路标」随本分支同行，结案前向你保持单盲盖牌"
						}), /* @__PURE__ */ I("div", {
							className: "st-clasp-group",
							children: u ? /* @__PURE__ */ I(r, { children: [
								/* @__PURE__ */ I("button", {
									type: "button",
									className: "stone-clasp-btn is-strong",
									disabled: s,
									onClick: () => void z(),
									children: s ? "处理中…" : "［ 埋入本卷（向我盖牌） ］"
								}),
								/* @__PURE__ */ I("span", {
									className: "clasp-divider",
									children: "｜"
								}),
								/* @__PURE__ */ I("button", {
									type: "button",
									className: "stone-clasp-btn",
									disabled: s,
									onClick: () => void B(),
									children: s ? "生成中…" : "［ 换一条 ］"
								})
							] }) : /* @__PURE__ */ I("button", {
								type: "button",
								className: "stone-clasp-btn is-strong",
								disabled: s,
								onClick: () => void R(),
								children: s ? "正在生成暗线候选…" : "［ 生成盖牌候选 ］"
							})
						})]
					})
				]
			})
		]
	});
}
//#endregion
//#region src/sillytavern/Reader.jsx
function fn({ view: e, onOpenDrawer: t, onImport: n }) {
	return /* @__PURE__ */ I("div", {
		className: "st-empty st-empty-epigraph",
		children: [
			/* @__PURE__ */ I("div", {
				className: "st-epigraph-maxim",
				"aria-label": "空卷四行指路铭",
				children: [
					/* @__PURE__ */ I("p", { children: "一页尚白，墨线未定。" }),
					/* @__PURE__ */ I("p", { children: "可择旧卷接续前尘，或于下方直接落笔开篇；" }),
					/* @__PURE__ */ I("p", { children: "若欲先探四下动静，可启底栏「听风声 · 抽签 · 埋暗线」，" }),
					/* @__PURE__ */ I("p", { children: "亦可在右侧唤出「同伴的回应」，听祂此际留话。" })
				]
			}),
			/* @__PURE__ */ I("h2", { children: "还没有正文" }),
			/* @__PURE__ */ I("p", { children: e?.selection ? "设置已经沿用；这里还没有正文，可以直接在下面写第一段。" : "选好聊天范围后，这里会显示原来的消息；也可以直接在下面写第一段。" }),
			/* @__PURE__ */ I("div", {
				className: "st-actions",
				children: [!e?.selection && /* @__PURE__ */ I("button", {
					type: "button",
					className: "button",
					onClick: () => t("adopt"),
					children: "去选接续范围"
				}), n && /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					onClick: n,
					children: "导入聊天记录"
				})]
			})
		]
	});
}
var pn = typeof on == "function" ? on : fn, mn = typeof un == "function" ? un : () => null;
function hn({ onCreate: e, onImport: t, onOpenDrawer: n }) {
	return /* @__PURE__ */ I("section", {
		className: "st-lobby",
		"aria-label": "开始",
		children: [
			/* @__PURE__ */ I("h2", { children: "从一段旧故事接着写" }),
			/* @__PURE__ */ I("ol", {
				className: "st-steps",
				children: [
					/* @__PURE__ */ I("li", { children: [/* @__PURE__ */ I("strong", { children: "导入聊天记录" }), /* @__PURE__ */ I("span", { children: "选一份酒馆导出的 .jsonl，或先导入角色卡和世界书。" })] }),
					/* @__PURE__ */ I("li", { children: [/* @__PURE__ */ I("strong", { children: "选从哪一句接着写" }), /* @__PURE__ */ I("span", { children: "挑好起止行，顺便确认谁是谁。" })] }),
					/* @__PURE__ */ I("li", { children: [/* @__PURE__ */ I("strong", { children: "开始续写" }), /* @__PURE__ */ I("span", { children: "在下面的框里写下第一句。" })] })
				]
			}),
			/* @__PURE__ */ I("div", {
				className: "st-actions",
				children: [
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button primary",
						onClick: t,
						children: "导入聊天记录"
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						onClick: e,
						children: "新建空白小剧场"
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button",
						onClick: () => n("home"),
						children: "看看已有资料"
					})
				]
			}),
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: "续写需要先在设置里连好模型；导入和整理资料不用。"
			})
		]
	});
}
var gn = (e, t) => e.querySelector(`[data-message-id="${String(t).replace(/["\\]/g, "\\$&")}"]`);
function _n({ state: e, controller: t, view: n, blocked: r, inert: i = !1, onOpenDrawer: a, onOpenSettings: o, onImport: s, onCreate: c, onCollapseMobileTools: l, request: u, requestAudio: d, signpostsCtrl: f = null }) {
	let [p, m] = M(""), [h, g] = M(""), [_, v] = M(!1), [y, b] = M("actor"), [x, C] = M(!1), [w, T] = M(""), E = j(null), D = j(null), k = j(0), A = j(0), N = j(""), P = j(0), F = n?.messages || [], L = n?.message_total || 0, R = e.translationMode === "bilingual" || e.translationMode === "zh_only" ? e.translationMode : "off", z = e.userProfile?.user_name || n?.selection?.mapping?.user_name || "", B = n?.selection?.mapping?.character_name || n?.title || "", V = (e) => {
		let n = String(e || "").trim();
		n && (b("actor"), C(!0), l?.(), t.setDraft(n, !1), T("已从上方互动卡片填入草稿，确认后点「续写」即可发出。"), requestAnimationFrame(() => D.current?.focus()));
	}, H = e.attempt || (U(n?.active_job) ? n.active_job : null), ee = !!(H && H.operation !== "discuss"), W = e.lastFailedJob && e.lastFailedJob.operation !== "discuss" ? e.lastFailedJob : null, te = y === "director" ? e.directorDraft || "" : e.draft || "", ne = y === "actor" && le(e.draft), G = me(e.outline), K = e.outlineRevision === n?.revision ? _e(e.outline) : null, re = Number.isInteger(e.currentIndex) ? e.currentIndex : e.offset || 0, ie = [...G].reverse().find((e) => e.index <= re), ae = e.query ? "搜索结果" : ie?.title || (G.length && re < G[0].index ? "开场" : "还没有章节"), oe = () => {
		k.current ||= requestAnimationFrame(() => {
			k.current = 0;
			let n = E.current;
			if (!n || e.query) return;
			let r = n.getBoundingClientRect().top + 36, i = null;
			for (let e of n.querySelectorAll("[data-message-id]")) if (e.getBoundingClientRect().top <= r) i = e;
			else break;
			let a = i ? Number(i.dataset.index) : e.offset || 0;
			if (Number.isInteger(a) && t.setCurrentIndex(a), !i) return;
			let o = Math.round(i.getBoundingClientRect().top - n.getBoundingClientRect().top);
			clearTimeout(A.current), A.current = setTimeout(() => t.writeScroll({
				offset: e.offset,
				message_id: i.dataset.messageId,
				delta: o
			}), 400);
		});
	};
	S(() => {
		let n = e.view?.scope;
		if (!n || !F.length) return;
		let r = `${n.theater_id}:${n.branch_id}:${e.offset}`;
		if (N.current === r || (N.current = r, e.focusMessage || e.query)) return;
		let i = t.readScroll?.();
		if (!i || i.offset !== e.offset || !i.message_id) return;
		let a = E.current;
		if (!a) return;
		let o = gn(a, i.message_id);
		if (!o) return;
		let s = Number(i.delta) || 0;
		a.scrollTop = o.getBoundingClientRect().top - a.getBoundingClientRect().top + a.scrollTop + s, requestAnimationFrame(oe);
	}, [
		e.view?.scope,
		e.offset,
		F.length,
		e.focusMessage,
		e.query
	]), S(() => {
		if (!e.focusMessage) return;
		let n = E.current;
		if (!n) return;
		let r = gn(n, e.focusMessage);
		if (!r) return;
		let i = r.getBoundingClientRect().top - n.getBoundingClientRect().top + n.scrollTop - 8;
		n.scrollTo({
			top: i,
			behavior: "auto"
		}), r.classList.add("st-message-focus"), setTimeout(() => r.classList.remove("st-message-focus"), 700), t.clearFocus(), requestAnimationFrame(oe);
	}, [
		e.focusMessage,
		e.view?.offset,
		F.length
	]), S(() => {
		if (!e.latestToken || P.current === e.latestToken) return;
		let t = F.some((e) => e?.optimistic);
		(e.offset || 0) + F.length < L && !t && !ee || (P.current = e.latestToken, requestAnimationFrame(() => {
			let e = E.current;
			e && (e.scrollTop = e.scrollHeight);
		}));
	}, [
		e.latestToken,
		e.offset,
		F.length,
		L,
		ee
	]), S(() => () => {
		cancelAnimationFrame(k.current), clearTimeout(A.current);
	}, []), S(() => {
		v(!1), T("");
	}, [
		e.view?.scope?.theater_id,
		e.view?.scope?.branch_id,
		e.view?.revision
	]), S(() => {
		C(!!ne);
	}, [e.view?.scope?.theater_id, e.view?.scope?.branch_id]), S(() => {
		ne && C(!0);
	}, [ne]);
	let se = O(() => R === "off" || !n || e.loading ? "" : F.filter((e) => e && !e.optimistic).map((e, t) => `${e.message_id || t}:${String(e.text || "").length}`).join("|"), [
		R,
		!!n,
		e.loading,
		F
	]);
	S(() => {
		if (R === "off" || !n || e.loading || typeof t?.requestParagraphTranslations != "function") return;
		let r = /* @__PURE__ */ new Set(), i = [], a = Number.isInteger(n?.offset) ? n.offset : Number.isInteger(e.offset) ? e.offset : 0;
		F.forEach((t, o) => {
			if (!t || t.optimistic) return;
			let s = e.query && Array.isArray(e.outline) ? e.outline.find((e) => e.message_id === t.message_id) : null, c = Number.isInteger(s?.index) ? s.index : e.query ? null : a + o, l = Number.isInteger(c) && L > 0 ? Math.max(0, L - 1 - c) : null, u = Kt(t.text, n?.display_regex_scripts, {
				role: t.role,
				depth: l,
				cardContext: {
					userName: z,
					charName: B || t.name || ""
				}
			});
			for (let e of u) e && !r.has(e) && (r.add(e), i.push(e));
		}), i.length > 0 && t.requestParagraphTranslations(i, n.scope?.theater_id);
	}, [
		R,
		e.loading,
		n?.scope?.theater_id,
		n?.scope?.branch_id,
		n?.revision,
		e.offset,
		e.query,
		se,
		e.translationEpoch
	]);
	let q = x || !!(_ && K), J = !e.query && (e.offset || 0) <= 0 && (e.offset || 0) + F.length >= L;
	return /* @__PURE__ */ I("section", {
		className: `st-reader${q ? " is-composer-expanded" : ""}`,
		"aria-label": "正文与输入",
		inert: i ? !0 : void 0,
		children: [
			/* @__PURE__ */ I("div", {
				className: "st-reading-toolbar",
				children: [
					/* @__PURE__ */ I("form", {
						onSubmit: (e) => {
							e.preventDefault(), t.refresh({
								offset: 0,
								query: p
							}), l?.();
						},
						children: [/* @__PURE__ */ I("label", {
							className: "st-field",
							children: ["在正文里找", /* @__PURE__ */ I("input", {
								value: p,
								onChange: (e) => m(e.target.value),
								placeholder: "搜几个字"
							})]
						}), /* @__PURE__ */ I("button", {
							className: "button small",
							disabled: !n || e.loading,
							children: "找"
						})]
					}),
					/* @__PURE__ */ I("form", {
						onSubmit: (e) => {
							e.preventDefault(), t.refresh({ offset: Math.max(0, Number(h) - 1) }), l?.();
						},
						children: [/* @__PURE__ */ I("label", {
							className: "st-field",
							children: ["跳到第几条", /* @__PURE__ */ I("input", {
								type: "number",
								min: "1",
								max: L || 1,
								value: h,
								onChange: (e) => g(e.target.value)
							})]
						}), /* @__PURE__ */ I("button", {
							className: "button small",
							disabled: !n || e.loading || !h,
							children: "去"
						})]
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button st-toolbar-link",
						onClick: () => {
							l?.(), a("requests");
						},
						children: "发送记录"
					})
				]
			}),
			n && /* @__PURE__ */ I("div", {
				className: "st-chapter-bar",
				children: [
					/* @__PURE__ */ I("span", {
						className: "st-chapter-title",
						title: ae,
						children: ae
					}),
					!!e.query && /* @__PURE__ */ I("span", {
						className: "st-query-chip",
						children: [/* @__PURE__ */ I("span", {
							className: "st-query-chip-text",
							title: e.query,
							children: ["搜：", e.query]
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button st-query-clear",
							disabled: e.loading,
							onClick: () => {
								m(""), t.refresh({
									offset: 0,
									query: ""
								});
							},
							children: "清除"
						})]
					}),
					/* @__PURE__ */ I("div", {
						className: "a-diminish-wing",
						"aria-hidden": "true",
						children: [/* @__PURE__ */ I("svg", {
							className: "a-diminish-svg",
							viewBox: "0 0 164 26",
							fill: "none",
							children: [
								/* @__PURE__ */ I("line", {
									x1: "2",
									y1: "22",
									x2: "162",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "8",
									y1: "7",
									x2: "8",
									y2: "22",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.4"
								}),
								/* @__PURE__ */ I("line", {
									x1: "21",
									y1: "9",
									x2: "21",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "34",
									y1: "10",
									x2: "34",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "47",
									y1: "11",
									x2: "47",
									y2: "22",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "60",
									y1: "12",
									x2: "60",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "73",
									y1: "13",
									x2: "73",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "86",
									y1: "14",
									x2: "86",
									y2: "22",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "99",
									y1: "15",
									x2: "99",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "112",
									y1: "16",
									x2: "112",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "125",
									y1: "17",
									x2: "125",
									y2: "22",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.1"
								}),
								/* @__PURE__ */ I("line", {
									x1: "138",
									y1: "18.2",
									x2: "138",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "151",
									y1: "19.2",
									x2: "151",
									y2: "22",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.3"
								}),
								/* @__PURE__ */ I("polygon", {
									points: "158,18.5 158.8,20.9 161.2,21.7 158.8,22.5 158,24.9 157.2,22.5 154.8,21.7 157.2,20.9",
									fill: "var(--axis-ink)"
								})
							]
						}), /* @__PURE__ */ I("div", {
							className: "a-diminish-numerals",
							children: "XII · IX · VI · III · I"
						})]
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: `st-translate-toggle${R === "off" ? "" : " is-active"}`,
						"data-mode": R,
						"aria-label": "切换中英对照模式",
						title: "点击切换：关闭 → 逐段中英对照 → 仅看中文译文",
						onClick: () => t.cycleTranslationMode?.(),
						children: e.translationLoading ? "译中…" : R === "bilingual" ? "译：对照" : R === "zh_only" ? "译：译文" : "译：关"
					}),
					R !== "off" && /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button st-glossary-jump",
						onClick: () => a("style", { openGlossary: !0 }),
						children: "词表"
					}),
					/* @__PURE__ */ I("span", {
						className: "st-chapter-position",
						children: L ? `${Math.min(L, Math.max(1, re + 1))} / ${L}` : "0 / 0"
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button st-chapter-latest",
						disabled: e.loading || !L,
						onClick: () => t.latest(),
						children: "回到最新"
					})
				]
			}),
			n && R !== "off" && e.translationError && /* @__PURE__ */ I("div", {
				className: "st-translate-notice",
				role: "status",
				children: [/* @__PURE__ */ I("span", {
					className: "st-translate-notice-text",
					children: e.translationError.detail || "翻译暂不可用，当前继续显示原文。"
				}), /* @__PURE__ */ I("div", {
					className: "st-translate-notice-actions",
					children: [[
						"ST_TRANSLATION_KEY_MISSING",
						"ST_TRANSLATION_NOT_CONFIGURED",
						"ST_TRANSLATION_AUTH_FAILED"
					].includes(e.translationError.code) && o && /* @__PURE__ */ I("button", {
						type: "button",
						className: "button small primary",
						onClick: () => o("translation"),
						children: "去配置 Google 翻译 Key"
					}), /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button",
						onClick: () => t.dismissTranslationError?.(),
						children: "收起"
					})]
				})]
			}),
			/* @__PURE__ */ I("div", {
				className: "st-reading-scroll",
				tabIndex: "0",
				"aria-label": "正文，可选择复制",
				ref: E,
				onScroll: oe,
				children: /* @__PURE__ */ I("div", {
					className: "st-reading-measure",
					children: [
						e.loading && /* @__PURE__ */ I("p", {
							className: "st-note",
							role: "status",
							children: "正在打开…"
						}),
						!n && !e.loading && /* @__PURE__ */ I(hn, {
							onImport: s,
							onCreate: c,
							onOpenDrawer: a
						}),
						n && !F.length && !e.loading && /* @__PURE__ */ I(pn, {
							view: n,
							onOpenDrawer: a,
							onImport: s
						}),
						F.map((i, a) => {
							let o = e.query && Array.isArray(e.outline) ? e.outline.find((e) => e.message_id === i.message_id) : null, s = Number.isInteger(n?.offset) ? n.offset : Number.isInteger(e.offset) ? e.offset : 0, c = Number.isInteger(o?.index) ? o.index : e.query ? null : s + a, l = String((Number.isInteger(c) ? c : (e.offset || 0) + a) + 1).padStart(3, "0"), f = Number.isInteger(c) && L > 0 ? Math.max(0, L - 1 - c) : null;
							return /* @__PURE__ */ I("article", {
								className: "st-message",
								"data-origin": i.source_ref ? "source" : "new",
								"data-message-id": i.message_id,
								"data-index": e.offset + a,
								"data-beat-num": l,
								children: [/* @__PURE__ */ I("header", { children: [/* @__PURE__ */ I("div", {
									className: "st-message-meta",
									children: [/* @__PURE__ */ I("strong", { children: i.name || (i.role === "user" ? "你" : "正文") }), /* @__PURE__ */ I("small", { children: [i.origin === "import" ? `来自原聊天 · 原行 ${i.source_ref?.source_line ?? i.source_ref?.line ?? "未提供"} · v${i.source_ref?.version ?? "?"}` : i.origin === "model" ? "模型回复" : i.origin === "greeting" ? "开场" : i.origin === "user" ? i.optimistic ? "刚发出 · 等待回复" : "新写的" : i.source_ref ? "来自原聊天" : "新写的", i.hidden ? " · 隐藏消息（只回看）" : ""] })]
								}), /* @__PURE__ */ I("button", {
									type: "button",
									className: "st-message-branch",
									disabled: r || !i.message_id || i.optimistic,
									title: "保留这条及之前的正文，另存为新分支",
									onClick: () => t.branchAt(i.message_id),
									children: "从这里分支"
								})] }), /* @__PURE__ */ I(qt, {
									text: i.text,
									role: i.role,
									depth: f,
									displayRegexScripts: n?.display_regex_scripts,
									cardContext: {
										userName: z,
										charName: B || i.name || ""
									},
									onComposerFill: V,
									translationMode: R,
									translations: e.translations,
									speech: u && d ? {
										request: u,
										requestAudio: d,
										scripts: i.speech,
										speaker: i.name || i.role === "user" && n?.selection?.mapping?.user_name || ""
									} : null
								})]
							}, i.message_id || `${e.offset}:${a}`);
						}),
						ee && /* @__PURE__ */ I(Je, {
							job: H,
							onCancel: (e) => t.cancelRequest(e)
						})
					]
				})
			}),
			n && /* @__PURE__ */ I("div", {
				className: "st-dock-shell",
				children: [
					/* @__PURE__ */ I("div", {
						className: `st-page-controls${J ? " is-single-page" : ""}`,
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								disabled: e.loading || e.offset <= 0,
								onClick: () => t.refresh({ offset: Math.max(0, e.offset - 20) }),
								children: "上一页"
							}),
							/* @__PURE__ */ I("span", { children: [
								L ? `${e.offset + 1}–${e.offset + F.length}` : "0",
								" / ",
								L,
								" 条",
								e.query ? " · 搜索结果" : ""
							] }),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								disabled: e.loading || e.offset + F.length >= L,
								onClick: () => t.refresh({ offset: e.offset + 20 }),
								children: "下一页"
							})
						]
					}),
					/* @__PURE__ */ I(Ye, {
						job: W,
						pending: e.pending,
						onRetry: (e) => t.retryUnsent(e),
						onAcceptPartial: (e) => t.acceptPartial(e),
						onDismiss: () => t.dismissLastFailedJob()
					}),
					/* @__PURE__ */ I("form", {
						className: `st-composer${y === "director" ? " is-director-mode" : ""}${q ? " is-mobile-expanded" : ""}${H ? " has-active-job" : ""}${ne ? " has-director-guard" : ""}`,
						onSubmit: (e) => {
							e.preventDefault(), T(""), C(!1), y === "director" ? (t.submit(!0), a("director")) : t.submit(!1);
						},
						children: [
							/* @__PURE__ */ I("div", {
								className: "st-composer-modes",
								role: "group",
								"aria-label": "发送对象",
								children: [
									/* @__PURE__ */ I("button", {
										type: "button",
										className: `st-mode-pill${y === "actor" ? " is-active" : ""}`,
										"aria-pressed": y === "actor",
										onClick: () => b("actor"),
										children: "续写正文（发给演员）"
									}),
									/* @__PURE__ */ I("button", {
										type: "button",
										className: `st-mode-pill${y === "director" ? " is-active" : ""}`,
										"aria-pressed": y === "director",
										onClick: () => b("director"),
										children: "场外讨论（发给导演）"
									}),
									/* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button st-composer-collapse",
										onClick: () => {
											T(""), v(!1), C(!1), D.current?.blur?.();
										},
										children: "收起"
									})
								]
							}),
							w && y === "actor" && /* @__PURE__ */ I("p", {
								className: "st-card-draft-notice",
								role: "status",
								children: w
							}),
							ne && /* @__PURE__ */ I("div", {
								className: "st-director-guard",
								role: "status",
								children: [/* @__PURE__ */ I("span", { children: "检测到这条输入像写给导演的场外指令，直接续写会交由演员生成正文。" }), /* @__PURE__ */ I("button", {
									type: "button",
									className: "button small primary",
									onClick: () => {
										t.moveDraftToDirector(), b("director"), a("director"), requestAnimationFrame(() => D.current?.focus());
									},
									children: "检测到你在跟导演说话 → 改发给导演"
								})]
							}),
							/* @__PURE__ */ I("label", {
								className: "st-field st-composer-bed",
								children: [/* @__PURE__ */ I("span", {
									className: "st-composer-label-text",
									children: y === "director" ? "场外讨论（发给导演）" : "继续写"
								}), /* @__PURE__ */ I("textarea", {
									ref: D,
									rows: "2",
									value: te,
									onFocus: () => {
										C(!0), l?.();
									},
									onChange: (e) => {
										(!y || y === "actor") && T(""), t.setDraft(e.target.value, y === "director");
									},
									placeholder: y === "director" ? "告诉导演你想怎么调整节奏、文风或世界书（提交后自动打开导演页）。" : "写下你的行动、对白，或要接续的一段文字。"
								})]
							}),
							/* @__PURE__ */ I("div", {
								className: "st-composer-actions",
								children: [
									f && /* @__PURE__ */ I(mn, { signpostsCtrl: f }),
									/* @__PURE__ */ I("span", {
										className: "st-composer-draft-hint",
										children: H ? `${Le[H.status] || "还在等结果"} · 草稿留在这个分支` : "草稿留在这个分支。"
									}),
									H && /* @__PURE__ */ I("button", {
										type: "button",
										className: "button small danger st-composer-stop",
										onClick: () => t.cancelRequest(H.request_id),
										children: "停止生成"
									}),
									H && /* @__PURE__ */ I("button", {
										type: "button",
										className: "button small st-composer-secondary",
										onClick: () => {
											t.checkRequest(), a("requests");
										},
										children: "查上次结果"
									}),
									y === "actor" && K && /* @__PURE__ */ I("button", {
										type: "button",
										className: "button st-composer-secondary",
										disabled: r,
										onClick: () => v(!0),
										children: "重 Roll 上一条"
									}),
									/* @__PURE__ */ I("button", {
										type: "submit",
										className: "button primary st-composer-submit",
										disabled: r || !te.trim(),
										children: y === "director" ? "发给导演" : "续写"
									})
								]
							}),
							_ && K && /* @__PURE__ */ I("div", {
								className: "st-reroll-confirm",
								role: "alertdialog",
								"aria-label": "确认重 Roll",
								children: [/* @__PURE__ */ I("p", { children: "会从上一句你的话重新生成一版，并另存一个新分支；旧回复还在原分支。" }), /* @__PURE__ */ I("div", {
									className: "st-actions",
									children: [/* @__PURE__ */ I("button", {
										type: "button",
										className: "button primary",
										disabled: r,
										onClick: () => {
											v(!1), t.reroll(K.message_id);
										},
										children: "确认重 Roll"
									}), /* @__PURE__ */ I("button", {
										type: "button",
										className: "button",
										onClick: () => v(!1),
										children: "取消"
									})]
								})]
							})
						]
					})
				]
			})
		]
	});
}
//#endregion
//#region src/sillytavern/TocRail.jsx
var vn = "(max-width: 1180px), (pointer: coarse), (hover: none), (max-width: 1440px) and (max-height: 560px)", yn = (e) => {
	if (!e) return "";
	let t = new Date(e);
	return Number.isNaN(t.getTime()) ? "" : `${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;
};
function bn({ state: e, controller: t, onCollapse: n, containerRef: r, tabIndex: i, modal: a = !1 }) {
	let [o, s] = M(""), [c, l] = M(!1), u = j(null), d = O(() => me(e.outline), [e.outline]), f = O(() => !he(e.outline), [e.outline]), p = O(() => new Map(d.map((e, t) => [e.message_id || e.index, t + 1])), [d]), m = O(() => {
		let e = o.trim().toLowerCase();
		return e ? d.filter((t) => `${t.title} ${t.name || ""} ${t.send_date || ""}`.toLowerCase().includes(e)) : d;
	}, [d, o]), h = Number.isInteger(e.currentIndex) ? e.currentIndex : e.offset || 0, g = [...d].reverse().find((e) => e.index <= h) || d[0];
	return S(() => {
		u.current?.scrollIntoView({ block: "nearest" });
	}, [g?.index, d.length]), /* @__PURE__ */ I("nav", {
		className: "st-toc",
		id: "st-toc",
		ref: r,
		tabIndex: i,
		role: a ? "dialog" : void 0,
		"aria-modal": a ? "true" : void 0,
		"aria-label": "章节目录",
		children: [/* @__PURE__ */ I("header", {
			className: "st-toc-head",
			children: [
				/* @__PURE__ */ I("div", {
					className: "st-toc-title",
					children: [
						/* @__PURE__ */ I("strong", { children: "目录" }),
						/* @__PURE__ */ I("small", { children: [d.length, " 个场景"] }),
						n && /* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button st-toc-collapse",
							onClick: n,
							children: "收起"
						})
					]
				}),
				/* @__PURE__ */ I("label", {
					className: "st-toc-search",
					children: /* @__PURE__ */ I("input", {
						"aria-label": "搜章节",
						value: o,
						onChange: (e) => s(e.target.value),
						placeholder: "搜章节…"
					})
				}),
				f && /* @__PURE__ */ I("div", {
					className: "st-toc-sort",
					children: c ? /* @__PURE__ */ I("div", {
						className: "st-toc-confirm",
						role: "alertdialog",
						"aria-label": "确认按原始行号整理",
						children: [/* @__PURE__ */ I("p", { children: "会按源文件行号重排，正文不删；当前阅读位置会跟到同一条消息。" }), /* @__PURE__ */ I("div", {
							className: "st-actions",
							children: [/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small primary",
								disabled: e.pending,
								onClick: () => {
									l(!1), t.sortMessages();
								},
								children: "确认整理"
							}), /* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								onClick: () => l(!1),
								children: "取消"
							})]
						})]
					}) : /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button",
						disabled: e.pending,
						onClick: () => l(!0),
						children: "按原始行号整理"
					})
				})
			]
		}), /* @__PURE__ */ I("div", {
			className: "st-toc-list",
			children: [
				e.outlineLoading && /* @__PURE__ */ I("p", {
					className: "st-note",
					role: "status",
					children: "正在读目录…"
				}),
				e.outlineError && /* @__PURE__ */ I("p", {
					className: "st-note",
					children: ["目录暂时没读出来：", e.outlineError]
				}),
				!e.outlineLoading && !e.outlineError && !d.length && /* @__PURE__ */ I("p", {
					className: "st-note",
					children: "还没有场景。写入第一条后，这里会出现章节。"
				}),
				!e.outlineLoading && !e.outlineError && d.length > 0 && !m.length && /* @__PURE__ */ I("p", {
					className: "st-note",
					children: "没有匹配的场景。"
				}),
				m.map((e) => {
					let r = e.index === g?.index, i = Number.isInteger(e.index) ? `#${String(e.index + 1).padStart(3, "0")}` : "";
					return /* @__PURE__ */ I("button", {
						type: "button",
						ref: r ? u : null,
						className: `st-toc-item${r ? " is-current" : ""}`,
						"aria-current": r ? "true" : void 0,
						title: e.title,
						"data-index": e.index,
						"data-message-id": e.message_id,
						"data-beat-mark": i,
						onClick: () => {
							t.jumpTo(e.index), typeof window < "u" && window.matchMedia?.(vn)?.matches && n?.();
						},
						children: [/* @__PURE__ */ I("span", {
							className: "st-toc-number",
							children: String(p.get(e.message_id || e.index) || 0).padStart(2, "0")
						}), /* @__PURE__ */ I("span", {
							className: "st-toc-text",
							children: [/* @__PURE__ */ I("span", {
								className: "st-toc-name",
								children: e.title
							}), /* @__PURE__ */ I("small", { children: [
								yn(e.send_date),
								e.name,
								e.hidden ? "隐藏" : ""
							].filter(Boolean).join(" · ") })]
						})]
					}, e.message_id || e.index);
				})
			]
		})]
	});
}
//#endregion
//#region ../extensions-src/react-dom-shim.js
var xn = globalThis.__storyExtensionRuntime?.ReactDOM;
if (!xn) throw Error("拓展界面尚未连接宿主 ReactDOM runtime。");
var { createPortal: Sn } = xn, Cn = Be, wn = (e) => Re[Number(e)] || $(e), Tn = (e) => ({
	system: "系统材料",
	user: "用户材料",
	assistant: "演员材料"
})[e] || $(e), En = (e) => (Array.isArray(e) ? e : e ? [e] : []).filter(Boolean);
function Dn(e) {
	let t = e.trigger || {}, n = [];
	t.constant && n.push("常驻"), En(t.keys).length && n.push("关键词"), t.vectorized && n.push("向量（未实现）");
	let r = [];
	e.semantics?.preventRecursion && r.push("防递归"), e.semantics?.excludeRecursion && r.push("不被递归");
	let i = n.length ? n.join(" + ") : "未设置触发";
	return r.length ? `${i}（${r.join(" / ")}）` : i;
}
function On(e) {
	let t = Cn[e.reason] || $(e.reason);
	return e.trigger?.vectorized && !e.trigger?.constant && !En(e.trigger?.keys).length && (t += "；向量触发本应用未实现"), t;
}
function kn({ state: e, controller: t, onClose: n }) {
	let [r, i] = M(""), [a, o] = M("all"), s = j(null), c = j(n);
	c.current = n;
	let l = e.worldbookDebug, u = l?.worldbook || [];
	S(() => {
		t.loadWorldbookDebug();
	}, [t]), S(() => {
		let e = (e) => {
			e.key === "Escape" && c.current?.();
		};
		window.addEventListener("keydown", e);
		let t = document.body.style.overflow;
		document.body.style.overflow = "hidden";
		let n = setTimeout(() => s.current?.focus(), 40);
		return () => {
			window.removeEventListener("keydown", e), document.body.style.overflow = t, clearTimeout(n);
		};
	}, []);
	let d = O(() => {
		let e = r.trim().toLowerCase();
		return u.filter((t) => {
			let n = t.trigger || {};
			return a === "sent" && !t.executed || a === "unsent" && t.executed || a === "constant" && !n.constant || a === "keyword" && !En(n.keys).length || a === "vector" && !n.vectorized ? !1 : !e || `${t.name || ""} ${t.record_id || ""} ${En(n.keys).join(" ")} ${En(n.secondary).join(" ")}`.toLowerCase().includes(e);
		});
	}, [
		u,
		r,
		a
	]), f = u.filter((e) => e.executed).length, p = u.filter((e) => e.trigger?.vectorized && !e.trigger?.constant && !En(e.trigger?.keys).length).length;
	return typeof document > "u" ? null : Sn(/* @__PURE__ */ I("div", {
		className: "st-wb-overlay",
		onMouseDown: (e) => {
			e.target === e.currentTarget && n();
		},
		children: /* @__PURE__ */ I("section", {
			className: "st-wb st-wbd",
			role: "dialog",
			"aria-modal": "true",
			"aria-label": "世界书调试",
			children: [
				/* @__PURE__ */ I("header", {
					className: "st-wb-head",
					children: [/* @__PURE__ */ I("div", { children: [/* @__PURE__ */ I("h2", { children: "世界书调试" }), /* @__PURE__ */ I("p", { children: "当前已采用的世界书 · 只读预览；这里不会改动任何东西。" })] }), /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button",
						onClick: n,
						children: "关闭"
					})]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-wbd-note",
					children: /* @__PURE__ */ I("p", { children: [
						/* @__PURE__ */ I("strong", { children: "常驻" }),
						"：每次请求都发。",
						/* @__PURE__ */ I("strong", { children: "关键词" }),
						"：扫描最近几条历史，主关键词命中（再按次关键词规则）才发。",
						/* @__PURE__ */ I("strong", { children: "向量" }),
						"：本应用没有实现；只有向量、没有关键词或常驻的条目",
						/* @__PURE__ */ I("strong", { children: "不会发" }),
						"。"
					] })
				}),
				/* @__PURE__ */ I("div", {
					className: "st-wb-tools",
					children: [
						/* @__PURE__ */ I("label", {
							className: "st-wb-search",
							children: /* @__PURE__ */ I("input", {
								ref: s,
								"aria-label": "搜索世界书条目",
								value: r,
								onChange: (e) => i(e.target.value),
								placeholder: "搜索条目名或关键词…"
							})
						}),
						/* @__PURE__ */ I("div", {
							className: "st-wb-filters",
							role: "group",
							"aria-label": "筛选世界书条目",
							children: [
								["all", "全部"],
								["sent", "会发"],
								["unsent", "不会发"],
								["constant", "常驻"],
								["keyword", "关键词"],
								["vector", "向量"]
							].map(([e, t]) => /* @__PURE__ */ I("button", {
								type: "button",
								"aria-pressed": a === e,
								onClick: () => o(e),
								children: t
							}, e))
						}),
						/* @__PURE__ */ I("span", {
							className: "st-wb-count",
							children: [
								"可见 ",
								d.length,
								" / 共 ",
								u.length,
								" · 会发 ",
								f,
								p ? ` · 只有向量 ${p}` : ""
							]
						})
					]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-wb-table-wrap",
					children: [
						/* @__PURE__ */ I("table", {
							className: "st-wb-table st-wbd-table",
							children: [/* @__PURE__ */ I("thead", { children: /* @__PURE__ */ I("tr", { children: [
								/* @__PURE__ */ I("th", {
									className: "st-wb-title",
									children: "条目"
								}),
								/* @__PURE__ */ I("th", { children: "触发" }),
								/* @__PURE__ */ I("th", { children: "关键词" }),
								/* @__PURE__ */ I("th", { children: "这次" }),
								/* @__PURE__ */ I("th", { children: "原因" }),
								/* @__PURE__ */ I("th", { children: "位置 / 深度 / 岗位 / 顺序" }),
								/* @__PURE__ */ I("th", { children: "字数" })
							] }) }), /* @__PURE__ */ I("tbody", { children: d.map((t, n) => {
								let r = t.trigger || {}, i = t.effective_values || {}, a = En(r.keys), o = En(r.secondary);
								return /* @__PURE__ */ I("tr", {
									className: t.executed ? void 0 : "is-private",
									children: [
										/* @__PURE__ */ I("td", {
											className: "st-wb-title",
											children: [/* @__PURE__ */ I("strong", { children: t.name || "未命名条目" }), /* @__PURE__ */ I("small", { children: [Ie[t.audience] || (t.audience === "author" ? "只给导演" : "公开设定"), t.source_id ? ` · ${Z(e.catalog, t.source_id, "世界书")}` : ""] })]
										}),
										/* @__PURE__ */ I("td", { children: Dn(t) }),
										/* @__PURE__ */ I("td", {
											className: "st-wbd-keys",
											children: [a.length ? a.join("、") : "—", o.length > 0 && /* @__PURE__ */ I("small", { children: [
												"次：",
												o.join("、"),
												"（",
												r.selectiveLogic === 0 ? "任一" : r.selectiveLogic === 1 ? "非全部" : r.selectiveLogic === 2 ? "全不" : r.selectiveLogic === 3 ? "全部" : "规则未支持",
												"）"
											] })]
										}),
										/* @__PURE__ */ I("td", { children: t.executed ? /* @__PURE__ */ I("strong", { children: "会发" }) : /* @__PURE__ */ I("span", {
											className: "st-wb-muted",
											children: "不会发"
										}) }),
										/* @__PURE__ */ I("td", { children: [On(t), t.issues?.length > 0 && /* @__PURE__ */ I("details", { children: [/* @__PURE__ */ I("summary", { children: [t.issues.length, " 条说明"] }), /* @__PURE__ */ I("ul", { children: t.issues.map((e, t) => /* @__PURE__ */ I("li", { children: e.detail || e.code }, t)) })] })] }),
										/* @__PURE__ */ I("td", { children: [
											wn(i.position),
											" · ",
											$(i.depth),
											" · ",
											Tn(i.role),
											" · ",
											$(i.order)
										] }),
										/* @__PURE__ */ I("td", { children: t.character_count || 0 })
									]
								}, t.record_id || n);
							}) })]
						}),
						e.worldbookDebugLoading && !u.length && /* @__PURE__ */ I("p", {
							className: "st-note st-wb-empty",
							role: "status",
							children: "正在计算这次的世界书状态…"
						}),
						e.worldbookDebugError && /* @__PURE__ */ I("p", {
							className: "st-note st-wb-empty st-warning",
							role: "alert",
							children: e.worldbookDebugError
						}),
						!e.worldbookDebugLoading && !e.worldbookDebugError && !u.length && /* @__PURE__ */ I("p", {
							className: "st-note st-wb-empty",
							children: "当前分支没有已采用的世界书，或者世界书里没有条目。"
						}),
						!e.worldbookDebugLoading && u.length > 0 && !d.length && /* @__PURE__ */ I("p", {
							className: "st-note st-wb-empty",
							children: "没有匹配的条目。"
						})
					]
				}),
				/* @__PURE__ */ I("footer", {
					className: "st-wb-foot",
					children: [/* @__PURE__ */ I("span", {
						className: "st-wb-count",
						children: [
							"共 ",
							l?.message_count ?? 0,
							" 条消息 · ",
							l?.character_count ?? 0,
							" 字（这次组装）"
						]
					}), /* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [/* @__PURE__ */ I("button", {
							type: "button",
							className: "button",
							onClick: () => t.loadWorldbookDebug(),
							children: e.worldbookDebugLoading ? "正在刷新…" : "刷新"
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "button primary",
							onClick: n,
							children: "关闭"
						})]
					})]
				})
			]
		})
	}), document.body);
}
//#endregion
//#region src/sillytavern/HomePage.jsx
function An({ state: e, controller: t, go: n }) {
	let [i, a] = M("chat"), o = e.importResult;
	return /* @__PURE__ */ I("section", {
		className: "st-import-block",
		"aria-label": "导入资料",
		children: [
			/* @__PURE__ */ I("div", {
				className: "st-import-row",
				children: [
					/* @__PURE__ */ I("label", {
						className: "st-field",
						children: ["导入什么", /* @__PURE__ */ I("select", {
							value: i,
							onChange: (e) => a(e.target.value),
							children: Object.entries(Me).map(([e, t]) => /* @__PURE__ */ I("option", {
								value: e,
								children: t
							}, e))
						})]
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button primary",
						disabled: e.importing,
						onClick: () => t.importFile(i),
						children: e.importing ? "正在读取并保存…" : "导入文件"
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						disabled: e.importing,
						onClick: () => n("st"),
						children: "从本机酒馆导入"
					})
				]
			}),
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: "聊天记录用 .jsonl；角色卡用 .png；世界书和预设用 .json。「从本机酒馆导入」会直接列出酒馆目录里的文件，不用逐个翻文件夹。"
			}),
			o && /* @__PURE__ */ I("section", {
				className: `st-import-result ${o.status === "error" ? "is-error" : ""}`,
				role: o.status === "error" ? "alert" : "status",
				"aria-label": "导入结果",
				children: [/* @__PURE__ */ I("h3", { children: Ge(o) }), o.status === "error" ? /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("p", { children: o.message }), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: /* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						onClick: () => t.dismissImportResult(),
						children: "知道了"
					})
				})] }) : /* @__PURE__ */ I(r, { children: [
					/* @__PURE__ */ I("p", {
						className: "st-import-summary",
						children: We(o.kind, o.summary)
					}),
					o.diff && o.diff.base_version != null && /* @__PURE__ */ I("p", {
						className: "st-note",
						children: [
							"比上一版：新增 ",
							ge(o.diff.added),
							" 项，改了 ",
							ge(o.diff.changed),
							" 项，去掉 ",
							ge(o.diff.removed),
							" 项。原来用的版本还在。"
						]
					}),
					o.requiresSelection && /* @__PURE__ */ I("p", {
						className: "st-note",
						children: "这份文件有些内容要你确认，接续时会逐条列出来。"
					}),
					/* @__PURE__ */ I(Jt, { values: o.issues }),
					/* @__PURE__ */ I("p", {
						className: "st-note",
						children: "原文件已经存好，但还没用到故事里。"
					}),
					/* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [/* @__PURE__ */ I("button", {
							type: "button",
							className: "button primary",
							onClick: async () => {
								let r = o?.source;
								if (!e.view) {
									let e = (o?.filename || "新小剧场").replace(/\.[^.]+$/, "") + " 的接续";
									await t.create(e);
								}
								t.dismissImportResult(), o?.kind === "preset" ? n("style") : n("adopt", r ? { preselect: r } : null);
							},
							children: e.view ? o?.kind === "preset" ? "去设置文风" : o?.kind === "worldbook" ? "去选择要用的条目" : "去设置接续范围" : "新建小剧场并设置接续"
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							onClick: () => t.dismissImportResult(),
							children: "先放着"
						})]
					})
				] })]
			})
		]
	});
}
function jn({ state: e, go: t }) {
	let n = e.catalog?.sources || [];
	return n.length ? /* @__PURE__ */ I("section", {
		className: "st-home-section",
		"aria-label": "已保存的资料",
		children: [/* @__PURE__ */ I("h3", { children: ["已保存的资料 ", /* @__PURE__ */ I("span", {
			className: "st-count",
			children: n.length
		})] }), /* @__PURE__ */ I("ul", {
			className: "st-source-rows",
			children: n.map((e) => {
				let n = e.latest_version ?? e.versions?.at(-1)?.version;
				return /* @__PURE__ */ I("li", { children: /* @__PURE__ */ I("button", {
					type: "button",
					className: "st-source-row",
					onClick: () => t("source", {
						source_id: e.source_id,
						version: n
					}),
					children: [
						/* @__PURE__ */ I("span", {
							className: "st-source-name",
							children: e.filename || "未命名资料"
						}),
						/* @__PURE__ */ I("span", {
							className: "st-source-meta",
							children: [
								Me[e.kind] || e.kind,
								" · v",
								n,
								e.versions?.length > 1 ? ` · ${e.versions.length} 个版本` : "",
								e.defaults && Object.keys(e.defaults).length > 0 ? " · 已设全局默认" : ""
							]
						}),
						e.archived && /* @__PURE__ */ I("span", {
							className: "tag",
							children: "已收起"
						})
					]
				}) }, e.source_id);
			})
		})]
	}) : /* @__PURE__ */ I("section", {
		className: "st-home-section",
		children: [/* @__PURE__ */ I("h3", { children: "已保存的资料" }), /* @__PURE__ */ I("p", {
			className: "st-note",
			children: "还没有。先导入一份聊天记录或角色卡。"
		})]
	});
}
function Mn({ state: e, go: t }) {
	let n = e.view;
	return /* @__PURE__ */ I("section", {
		className: "st-home-section",
		"aria-label": "快捷入口",
		children: [/* @__PURE__ */ I("h3", { children: "工作台与辅助工具" }), /* @__PURE__ */ I("div", {
			className: "st-entry-grid",
			children: [
				/* @__PURE__ */ I("button", {
					type: "button",
					className: "st-entry",
					onClick: () => t("adopt"),
					children: [/* @__PURE__ */ I("strong", { children: "世界书与接续" }), /* @__PURE__ */ I("span", { children: n?.selection?.chat ? "已经选过聊天范围" : "还没设置" })]
				}),
				/* @__PURE__ */ I("button", {
					type: "button",
					className: "st-entry",
					onClick: () => t("style"),
					children: [/* @__PURE__ */ I("strong", { children: "预设与文风" }), /* @__PURE__ */ I("span", { children: n?.arrangement?.mode ? "已经设过" : "还没设置" })]
				}),
				/* @__PURE__ */ I("button", {
					type: "button",
					className: "st-entry",
					onClick: () => t("director"),
					children: [/* @__PURE__ */ I("strong", { children: "导演讨论" }), /* @__PURE__ */ I("span", { children: [n?.director_messages?.length || 0, " 条讨论"] })]
				}),
				/* @__PURE__ */ I("button", {
					type: "button",
					className: "st-entry",
					onClick: () => t("requests"),
					children: [/* @__PURE__ */ I("strong", { children: "发送记录" }), /* @__PURE__ */ I("span", { children: n?.active_job ? "有一次发送在处理" : "查看上一次发送" })]
				})
			]
		})]
	});
}
function Nn({ state: e, controller: t, blocked: n }) {
	let [i, a] = M(""), [o, s] = M(""), [c, l] = M("blank");
	return /* @__PURE__ */ I("details", {
		className: "st-manage",
		children: [
			/* @__PURE__ */ I("summary", { children: "小剧场管理" }),
			/* @__PURE__ */ I("form", {
				className: "st-actions",
				onSubmit: (n) => {
					n.preventDefault(), t.create(i || "新小剧场", e.view && c !== "blank" ? { copy: c } : {}), l("blank");
				},
				children: [
					/* @__PURE__ */ I("label", {
						className: "st-field",
						children: ["新小剧场名字", /* @__PURE__ */ I("input", {
							value: i,
							onChange: (e) => a(e.target.value),
							placeholder: "比如：路标台"
						})]
					}),
					e.view && /* @__PURE__ */ I("label", {
						className: "st-field",
						children: ["起点", /* @__PURE__ */ I("select", {
							value: c,
							onChange: (e) => l(e.target.value),
							children: [
								/* @__PURE__ */ I("option", {
									value: "blank",
									children: "空白（重新设置）"
								}),
								/* @__PURE__ */ I("option", {
									value: "settings",
									children: "沿用当前设置（不带正文）"
								}),
								/* @__PURE__ */ I("option", {
									value: "full",
									children: "连正文一起复制"
								})
							]
						})]
					}),
					/* @__PURE__ */ I("button", {
						className: "button",
						disabled: e.view ? n : e.loading || e.pending,
						children: "新建"
					})
				]
			}),
			e.view && /* @__PURE__ */ I("p", {
				className: "st-note",
				children: "“沿用设置”会带上接续范围、人物映射、世界书和预设；正文从空白开始。"
			}),
			e.view && /* @__PURE__ */ I(r, { children: [
				/* @__PURE__ */ I("form", {
					className: "st-actions",
					onSubmit: (e) => {
						e.preventDefault(), t.write("branch", { title: o || "新分支" });
					},
					children: [/* @__PURE__ */ I("label", {
						className: "st-field",
						children: ["从当前位置另存一个分支", /* @__PURE__ */ I("input", {
							value: o,
							onChange: (e) => s(e.target.value),
							placeholder: "比如：另一种走法"
						})]
					}), /* @__PURE__ */ I("button", {
						className: "button",
						disabled: n,
						children: "另存分支"
					})]
				}),
				/* @__PURE__ */ I("button", {
					type: "button",
					className: "button",
					disabled: n,
					onClick: () => t.write("stop"),
					children: "以后不再自动用这些资料"
				}),
				/* @__PURE__ */ I("p", {
					className: "st-note",
					children: "只影响以后发出去的内容；原文件、已有正文和记录都保留。"
				})
			] }),
			/* @__PURE__ */ I("button", {
				type: "button",
				className: "button small",
				disabled: e.loading,
				onClick: () => {
					t.catalog(), e.view && t.refresh();
				},
				children: "刷新已保存状态"
			})
		]
	});
}
function Pn({ state: e, controller: t, blocked: n, go: r }) {
	return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [
			/* @__PURE__ */ I(An, {
				state: e,
				controller: t,
				go: r
			}),
			/* @__PURE__ */ I(jn, {
				state: e,
				go: r
			}),
			/* @__PURE__ */ I(Mn, {
				state: e,
				go: r
			}),
			/* @__PURE__ */ I(Nn, {
				state: e,
				controller: t,
				blocked: n
			})
		]
	});
}
//#endregion
//#region src/sillytavern/SourcePage.jsx
function Fn({ state: e, controller: t, params: n, go: r, blocked: i }) {
	let a = (e.catalog?.sources || []).find((e) => e.source_id === n?.source_id);
	if (!a) return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [/* @__PURE__ */ I("p", {
			className: "st-note",
			children: "这份资料已经不在列表里了，可能是刚被收起或移走。"
		}), /* @__PURE__ */ I("button", {
			type: "button",
			className: "button",
			onClick: () => r("home"),
			children: "返回资料"
		})]
	});
	let o = [...a.versions || []].reverse(), s = n?.version ?? a.latest_version ?? o[0]?.version, c = e.directories[J({
		source_id: a.source_id,
		version: s
	})], l = (e) => t.loadDirectory(a.source_id, e);
	return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [
			/* @__PURE__ */ I("header", {
				className: "st-page-head",
				children: [/* @__PURE__ */ I("div", { children: [/* @__PURE__ */ I("h2", { children: a.filename }), /* @__PURE__ */ I("p", {
					className: "st-note",
					children: [
						Me[a.kind] || a.kind,
						" · 共 ",
						o.length,
						" 个版本",
						a.archived ? " · 已收起（现在还在用）" : ""
					]
				})] }), /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					onClick: () => r("home"),
					children: "返回"
				})]
			}),
			/* @__PURE__ */ I("ul", {
				className: "st-version-rows",
				children: o.map((e) => /* @__PURE__ */ I("li", {
					className: e.version === s ? "is-active" : "",
					children: [/* @__PURE__ */ I("div", { children: [/* @__PURE__ */ I("strong", { children: ["v", e.version] }), /* @__PURE__ */ I("small", { children: [e.filename, e.saved_at ? ` · ${e.saved_at}` : ""] })] }), /* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								onClick: () => l(e.version),
								children: "看内容"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								onClick: () => t.readOriginal(a.source_id, e.version),
								children: "看原文件"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								onClick: () => r("adopt", { preselect: {
									source_id: a.source_id,
									version: e.version,
									kind: a.kind
								} }),
								children: "用这份接续"
							})
						]
					})]
				}, e.version))
			}),
			c?.status === "loading" && /* @__PURE__ */ I("p", {
				className: "st-note",
				role: "status",
				children: "正在读取内容…"
			}),
			c?.status === "error" && /* @__PURE__ */ I("p", {
				className: "st-error-text",
				role: "alert",
				children: c.error
			}),
			c?.status === "ready" && c.data && /* @__PURE__ */ I("section", {
				className: "st-directory",
				"aria-label": "内容清单",
				children: [/* @__PURE__ */ I("h3", { children: ["内容清单 · v", s] }), /* @__PURE__ */ I(Zt, {
					records: c.data.records || [],
					preset: a.kind === "preset",
					emptyText: "这份资料没有可列的条目。",
					onRead: (e) => t.readOriginal(a.source_id, s, e.record_id)
				})]
			}),
			/* @__PURE__ */ I("section", {
				className: "st-page-foot",
				children: [/* @__PURE__ */ I("button", {
					type: "button",
					className: "button",
					disabled: e.importing || i,
					onClick: () => t.importFile(a.kind, a.source_id),
					children: "导入这个来源的新版本"
				}), !a.archived && /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button danger",
					disabled: i,
					onClick: () => t.archive(a.source_id),
					children: "收起这份资料（保留原文件）"
				})]
			}),
			e.archive?.dependencies?.length > 0 && /* @__PURE__ */ I("section", {
				className: "st-confirm",
				"aria-label": "确认收起",
				children: [
					/* @__PURE__ */ I("h3", { children: "这份资料还有地方在用" }),
					/* @__PURE__ */ I("ul", { children: e.archive.dependencies.map((e, t) => /* @__PURE__ */ I("li", { children: e.title || e.theater_id || String(e) }, t)) }),
					/* @__PURE__ */ I("p", {
						className: "st-note",
						children: "确认后只是以后不再自动用它；原文件、已有正文和引用都保留。"
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						onClick: () => t.archive(e.archive.source_id, !0),
						children: "确认收起，保留原文件"
					})
				]
			})
		]
	});
}
//#endregion
//#region src/sillytavern/EntryWorkbench.jsx
var In = (e) => e.source_settings || {}, Ln = (e) => In(e).position ?? e.position, Rn = (e) => In(e).depth ?? e.depth, zn = (e) => In(e).role ?? e.role, Bn = (e) => In(e).order ?? e.order, Vn = (e) => !!(In(e).preventRecursion ?? In(e).prevent_recursion ?? e.raw?.preventRecursion ?? e.raw?.prevent_recursion), Hn = (e) => !!(In(e).excludeRecursion ?? In(e).exclude_recursion ?? e.raw?.excludeRecursion ?? e.raw?.exclude_recursion), Un = (e) => e === !0 ? "true" : e === !1 ? "false" : "", Wn = (e) => $(e.name || e.comment || e.identifier || e.record_id), Gn = (e) => $(e.key || e.identifier || e.record_id), Kn = (e) => ({
	system: "系统材料",
	user: "用户材料",
	assistant: "演员材料"
})[e] || $(e);
function qn({ record: e, selected: t, override: n, disabled: i, maxChars: a = 524288, onSelect: o, onChange: s }) {
	let c = n || {}, l = Array.isArray(e.key) ? e.key : e.key ? [e.key] : [], u = [
		e.source_settings?.constant ? "常驻" : null,
		l.length ? "关键词" : null,
		e.source_settings?.vectorized || e.vectorized ? "向量（未实现）" : null
	].filter(Boolean).join(" + ") || "未设置触发", d = [Vn(e) ? "防递归" : null, Hn(e) ? "不被递归" : null].filter(Boolean), f = (e, t) => {
		let n = { ...c };
		t === "" || t === null ? delete n[e] : e === "prevent_recursion" || e === "exclude_recursion" ? n[e] = t === "true" : (n[e] = e === "role" ? t : Number(t), e === "depth" && (n.position = 4)), s(Object.keys(n).length ? n : {}, !0);
	}, p = t && Object.keys(c).length > 0;
	return /* @__PURE__ */ I("tr", {
		className: p ? "is-changed" : void 0,
		children: [
			/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("input", {
				type: "checkbox",
				checked: t,
				disabled: i,
				"aria-label": `选择 ${Wn(e)}`,
				onChange: () => o(!t)
			}) }),
			/* @__PURE__ */ I("td", {
				className: "st-wb-title",
				children: [
					/* @__PURE__ */ I("strong", { children: Wn(e) }),
					/* @__PURE__ */ I("small", { children: [
						Gn(e),
						" · ",
						e.character_count || 0,
						" 字"
					] }),
					/* @__PURE__ */ I("small", { children: [
						"触发：",
						u,
						l.length ? `（${l.join("、")}）` : ""
					] }),
					/* @__PURE__ */ I("small", { children: [
						"原设置：位置 ",
						$(Ln(e)),
						" · 深度 ",
						$(Rn(e)),
						" · 岗位 ",
						Kn(zn(e)),
						Bn(e) == null ? "" : ` · 顺序 ${Bn(e)}`,
						d.length ? ` · ${d.join("/")}` : ""
					] }),
					i && /* @__PURE__ */ I("small", {
						className: "st-warning",
						children: [
							"超过 ",
							Number(a).toLocaleString(),
							" 字，不能采用"
						]
					})
				]
			}),
			t ? /* @__PURE__ */ I(r, { children: [
				/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("select", {
					"aria-label": `${Wn(e)} 插入位置`,
					value: c.position ?? "",
					onChange: (e) => f("position", e.target.value),
					children: [/* @__PURE__ */ I("option", {
						value: "",
						children: "跟原设置"
					}), Re.map((e, t) => /* @__PURE__ */ I("option", {
						value: t,
						children: e
					}, t))]
				}) }),
				/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("input", {
					"aria-label": `${Wn(e)} 消息深度`,
					type: "number",
					min: "0",
					step: "1",
					placeholder: $(Rn(e)),
					value: c.depth ?? "",
					onChange: (e) => f("depth", e.target.value)
				}) }),
				/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("select", {
					"aria-label": `${Wn(e)} 消息角色`,
					value: c.role ?? "",
					onChange: (e) => f("role", e.target.value),
					children: [
						/* @__PURE__ */ I("option", {
							value: "",
							children: "跟原设置"
						}),
						/* @__PURE__ */ I("option", {
							value: "system",
							children: "系统材料"
						}),
						/* @__PURE__ */ I("option", {
							value: "user",
							children: "用户材料"
						}),
						/* @__PURE__ */ I("option", {
							value: "assistant",
							children: "演员材料"
						})
					]
				}) }),
				/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("input", {
					"aria-label": `${Wn(e)} 优先顺序`,
					type: "number",
					step: "1",
					placeholder: $(Bn(e)),
					value: c.order ?? "",
					onChange: (e) => f("order", e.target.value)
				}) }),
				/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("select", {
					"aria-label": `${Wn(e)} 防递归`,
					title: "开启后，本条被激活时不会再去递归触发其他条目",
					value: Un(c.prevent_recursion),
					onChange: (e) => f("prevent_recursion", e.target.value),
					children: [
						/* @__PURE__ */ I("option", {
							value: "",
							children: "跟原设置"
						}),
						/* @__PURE__ */ I("option", {
							value: "true",
							children: "是"
						}),
						/* @__PURE__ */ I("option", {
							value: "false",
							children: "否"
						})
					]
				}) }),
				/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("select", {
					"aria-label": `${Wn(e)} 不被递归`,
					title: "开启后，本条不会被其他条目递归触发（仅聊天记录触发）",
					value: Un(c.exclude_recursion),
					onChange: (e) => f("exclude_recursion", e.target.value),
					children: [
						/* @__PURE__ */ I("option", {
							value: "",
							children: "跟原设置"
						}),
						/* @__PURE__ */ I("option", {
							value: "true",
							children: "是"
						}),
						/* @__PURE__ */ I("option", {
							value: "false",
							children: "否"
						})
					]
				}) }),
				/* @__PURE__ */ I("td", { children: p && /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					onClick: () => s({}, !0),
					children: "恢复"
				}) })
			] }) : /* @__PURE__ */ I("td", {
				colSpan: "7",
				className: "st-wb-muted",
				children: "勾选后可以改这一条在这里的插入方式与递归设置"
			})
		]
	});
}
function Jn({ mode: e = "worldbook", title: t, subtitle: n, records: r = [], selected: i = [], overrides: a = {}, blockedIds: o = [], maxRecordCharacters: s = 524288, itemId: c, onClose: l, onApply: u, onEdit: d }) {
	let f = c || ((e) => e.record_id), [p, m] = M(i), [h, g] = M(a || {}), [_, v] = M(""), [y, b] = M("all"), [x, C] = M({
		position: "",
		depth: "",
		role: "",
		order: "",
		prevent_recursion: "",
		exclude_recursion: ""
	}), w = j(null), T = j(l);
	T.current = l;
	let E = O(() => new Set(p), [p]), D = O(() => new Set(o), [o]), k = e === "preset", A = O(() => new Set(r.filter(ue).map(f)), [r, f]);
	S(() => {
		let e = (e) => {
			e.key === "Escape" && T.current?.();
		};
		window.addEventListener("keydown", e);
		let t = document.body.style.overflow;
		document.body.style.overflow = "hidden";
		let n = setTimeout(() => w.current?.focus(), 40);
		return () => {
			window.removeEventListener("keydown", e), document.body.style.overflow = t, clearTimeout(n);
		};
	}, []);
	let N = O(() => {
		let e = _.trim().toLowerCase();
		return r.filter((t) => {
			let n = f(t);
			return y === "selected" && !E.has(n) || y === "changed" && !k && !Object.keys(h[n] || {}).length || y === "private" && !A.has(n) ? !1 : !e || `${Wn(t)} ${Gn(t)} ${t.name || ""} ${t.comment || ""}`.toLowerCase().includes(e);
		});
	}, [
		r,
		_,
		y,
		E,
		h,
		A,
		k,
		f
	]), P = (e, t) => {
		(!D.has(e) || E.has(e)) && m((n) => t ? r.filter((t) => f(t) === e || n.includes(f(t))).map(f) : n.filter((t) => t !== e));
	}, F = (e) => {
		let t = N.map(f).filter((e) => !D.has(e));
		m((n) => e ? r.filter((e) => n.includes(f(e)) || t.includes(f(e))).map(f) : n.filter((e) => !t.includes(e)));
	}, L = (e, t) => {
		g((n) => {
			let r = { ...n };
			return !t || !Object.keys(t).length ? delete r[e] : r[e] = t, r;
		});
	}, R = () => {
		if (k) return;
		let e = {};
		x.position !== "" && (e.position = Number(x.position)), x.depth !== "" && (e.depth = Number(x.depth), x.position === "" && (e.position = 4)), x.role !== "" && (e.role = x.role), x.order !== "" && (e.order = Number(x.order)), x.prevent_recursion !== "" && (e.prevent_recursion = x.prevent_recursion === "true"), x.exclude_recursion !== "" && (e.exclude_recursion = x.exclude_recursion === "true"), Object.keys(e).length && g((t) => {
			let n = { ...t };
			for (let t of p) n[t] = {
				...n[t] || {},
				...e
			};
			return n;
		});
	}, z = () => {
		g((e) => {
			let t = { ...e };
			for (let e of p) delete t[e];
			return t;
		});
	}, B = () => {
		let e = new Set(N.map(f));
		m((t) => t.filter((t) => !e.has(t)));
	}, V = () => {
		let e = Object.fromEntries(Object.entries(h).filter(([e]) => E.has(e)).filter(([, e]) => e && Object.keys(e).length));
		u({
			selected: r.map(f).filter((e) => E.has(e)),
			overrides: e
		});
	}, H = Object.keys(h).filter((e) => E.has(e)).length;
	return typeof document > "u" ? null : Sn(/* @__PURE__ */ I("div", {
		className: "st-wb-overlay",
		onMouseDown: (e) => {
			e.target === e.currentTarget && l();
		},
		children: /* @__PURE__ */ I("section", {
			className: "st-wb",
			role: "dialog",
			"aria-modal": "true",
			"aria-label": t,
			children: [
				/* @__PURE__ */ I("header", {
					className: "st-wb-head",
					children: [/* @__PURE__ */ I("div", { children: [/* @__PURE__ */ I("h2", { children: t }), /* @__PURE__ */ I("p", { children: n })] }), /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button st-wb-close",
						onClick: l,
						children: "关闭"
					})]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-wb-tools",
					children: [
						/* @__PURE__ */ I("label", {
							className: "st-wb-search",
							children: /* @__PURE__ */ I("input", {
								ref: w,
								"aria-label": "搜索条目",
								value: _,
								onChange: (e) => v(e.target.value),
								placeholder: "搜索条目名或关键词…"
							})
						}),
						/* @__PURE__ */ I("div", {
							className: "st-wb-filters",
							role: "group",
							"aria-label": "筛选条目",
							children: [
								["all", "全部"],
								["selected", k ? "已启用" : "已选"],
								...k ? [["private", "私人"]] : [["changed", "已改"]]
							].map(([e, t]) => /* @__PURE__ */ I("button", {
								type: "button",
								"aria-pressed": y === e,
								onClick: () => b(e),
								children: t
							}, e))
						}),
						/* @__PURE__ */ I("span", {
							className: "st-wb-count",
							children: [
								"可见 ",
								N.length,
								" / 共 ",
								r.length,
								k ? ` · 已启用 ${p.length}` : ` · 已选 ${p.length} · 已改 ${H}`
							]
						})
					]
				}),
				!k && /* @__PURE__ */ I("div", {
					className: "st-wb-bulk",
					children: [
						/* @__PURE__ */ I("span", { children: "批量改已选：" }),
						/* @__PURE__ */ I("select", {
							"aria-label": "批量插入位置",
							value: x.position,
							onChange: (e) => C({
								...x,
								position: e.target.value
							}),
							children: [/* @__PURE__ */ I("option", {
								value: "",
								children: "位置不改"
							}), Re.map((e, t) => /* @__PURE__ */ I("option", {
								value: t,
								children: e
							}, t))]
						}),
						/* @__PURE__ */ I("input", {
							"aria-label": "批量消息深度",
							type: "number",
							min: "0",
							step: "1",
							placeholder: "深度不改",
							value: x.depth,
							onChange: (e) => C({
								...x,
								depth: e.target.value
							})
						}),
						/* @__PURE__ */ I("select", {
							"aria-label": "批量消息角色",
							value: x.role,
							onChange: (e) => C({
								...x,
								role: e.target.value
							}),
							children: [
								/* @__PURE__ */ I("option", {
									value: "",
									children: "岗位不改"
								}),
								/* @__PURE__ */ I("option", {
									value: "system",
									children: "系统材料"
								}),
								/* @__PURE__ */ I("option", {
									value: "user",
									children: "用户材料"
								}),
								/* @__PURE__ */ I("option", {
									value: "assistant",
									children: "演员材料"
								})
							]
						}),
						/* @__PURE__ */ I("input", {
							"aria-label": "批量优先顺序",
							type: "number",
							step: "1",
							placeholder: "顺序不改",
							value: x.order,
							onChange: (e) => C({
								...x,
								order: e.target.value
							})
						}),
						/* @__PURE__ */ I("select", {
							"aria-label": "批量防递归",
							value: x.prevent_recursion,
							onChange: (e) => C({
								...x,
								prevent_recursion: e.target.value
							}),
							children: [
								/* @__PURE__ */ I("option", {
									value: "",
									children: "防递归不改"
								}),
								/* @__PURE__ */ I("option", {
									value: "true",
									children: "防递归：是"
								}),
								/* @__PURE__ */ I("option", {
									value: "false",
									children: "防递归：否"
								})
							]
						}),
						/* @__PURE__ */ I("select", {
							"aria-label": "批量不被递归",
							value: x.exclude_recursion,
							onChange: (e) => C({
								...x,
								exclude_recursion: e.target.value
							}),
							children: [
								/* @__PURE__ */ I("option", {
									value: "",
									children: "不被递归不改"
								}),
								/* @__PURE__ */ I("option", {
									value: "true",
									children: "不被递归：是"
								}),
								/* @__PURE__ */ I("option", {
									value: "false",
									children: "不被递归：否"
								})
							]
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "button small",
							onClick: R,
							children: "应用到已选"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							onClick: z,
							children: "恢复已选的原设置"
						})
					]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-wb-table-wrap",
					children: [/* @__PURE__ */ I("table", {
						className: "st-wb-table",
						children: [k ? /* @__PURE__ */ I("thead", { children: /* @__PURE__ */ I("tr", { children: [
							/* @__PURE__ */ I("th", { children: "启用" }),
							/* @__PURE__ */ I("th", {
								className: "st-wb-title",
								children: "条目"
							}),
							/* @__PURE__ */ I("th", { children: "角色 / 标记" }),
							/* @__PURE__ */ I("th", { children: "顺序" }),
							/* @__PURE__ */ I("th", { children: "字数" }),
							/* @__PURE__ */ I("th", { children: "备注" })
						] }) }) : /* @__PURE__ */ I("thead", { children: /* @__PURE__ */ I("tr", { children: [
							/* @__PURE__ */ I("th", { children: "选" }),
							/* @__PURE__ */ I("th", {
								className: "st-wb-title",
								children: "条目"
							}),
							/* @__PURE__ */ I("th", { children: "插入位置" }),
							/* @__PURE__ */ I("th", { children: "深度" }),
							/* @__PURE__ */ I("th", { children: "岗位" }),
							/* @__PURE__ */ I("th", { children: "顺序" }),
							/* @__PURE__ */ I("th", {
								title: "本条激活后不会去触发其他条目",
								children: "防递归"
							}),
							/* @__PURE__ */ I("th", {
								title: "本条不会被其他条目递归触发",
								children: "不被递归"
							}),
							/* @__PURE__ */ I("th", { children: "操作" })
						] }) }), /* @__PURE__ */ I("tbody", { children: N.map((e) => {
							let t = f(e);
							if (k) {
								let n = ue(e) || A.has(t);
								return /* @__PURE__ */ I("tr", {
									className: n ? "is-private" : void 0,
									children: [
										/* @__PURE__ */ I("td", { children: /* @__PURE__ */ I("input", {
											type: "checkbox",
											checked: E.has(t),
											"aria-label": `启用 ${Wn(e)}`,
											onChange: () => P(t, !E.has(t))
										}) }),
										/* @__PURE__ */ I("td", {
											className: "st-wb-title",
											children: [/* @__PURE__ */ I("strong", { children: Wn(e) }), /* @__PURE__ */ I("small", { children: Gn(e) })]
										}),
										/* @__PURE__ */ I("td", { children: [
											Kn(e.role) || "未指定",
											" / ",
											/* @__PURE__ */ I("span", {
												className: "st-wb-muted",
												children: $(e.marker || e.position)
											})
										] }),
										/* @__PURE__ */ I("td", { children: $(e.order) }),
										/* @__PURE__ */ I("td", { children: e.character_count || 0 }),
										/* @__PURE__ */ I("td", { children: n ? /* @__PURE__ */ I("span", {
											className: "st-wb-muted",
											children: "私人内容"
										}) : e.enabled === !1 ? /* @__PURE__ */ I("span", {
											className: "st-wb-muted",
											children: "原文件里关着"
										}) : "原文件里开着" })
									]
								}, t);
							}
							return /* @__PURE__ */ I(qn, {
								record: e,
								selected: E.has(t),
								disabled: D.has(t) && !E.has(t),
								maxChars: s,
								override: h[t],
								onSelect: (e) => P(t, e),
								onChange: (e) => L(t, e)
							}, t);
						}) })]
					}), !N.length && /* @__PURE__ */ I("p", {
						className: "st-note st-wb-empty",
						children: "没有匹配的条目。"
					})]
				}),
				/* @__PURE__ */ I("footer", {
					className: "st-wb-foot",
					children: [/* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								onClick: () => F(!0),
								children: k ? "启用可见" : "全选可见"
							}),
							k ? /* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								onClick: B,
								children: "停用可见"
							}) : /* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								onClick: () => F(!1),
								children: "全不选可见"
							}),
							k && d && /* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								onClick: d,
								children: "编辑正文/另存副本"
							})
						]
					}), /* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [/* @__PURE__ */ I("button", {
							type: "button",
							className: "button",
							onClick: l,
							children: "取消"
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "button primary",
							onClick: V,
							children: k ? "保存这些启用项" : "保存这些调整"
						})]
					})]
				})
			]
		})
	}), document.body);
}
//#endregion
//#region src/sillytavern/AdoptionPage.jsx
var Yn = 524288, Xn = 131072, Zn = () => ({
	chat: null,
	character: null,
	books: [],
	memory: null,
	mapping: {
		user_name: "",
		character_name: "",
		persona: ""
	},
	context_messages: 12
}), Qn = (e) => (e || []).filter((e) => e.record_type === "chat_message" && e.is_system !== !0 && e.hidden !== !0).map((e) => e.source_line).filter(Number.isInteger), $n = (e, t) => (e.books || []).some((e) => Y(e) === Y(t)), er = (e = {}) => Object.fromEntries(Object.entries(e || {}).filter(([, e]) => e && Object.keys(e).length > 0)), tr = (e) => e?.enabled !== !1 && e?.disable !== !0 && e?.source_settings?.disable !== !0 && e?.source_settings?.enabled !== !1;
function nr(e, t) {
	if (e?.selection) return {
		...Zn(),
		...e.selection,
		mapping: {
			...Zn().mapping,
			...e.selection.mapping
		}
	};
	let n = Zn();
	return t && (n.mapping = {
		...n.mapping,
		...t
	}), n;
}
function rr(e = []) {
	if (!Array.isArray(e) || e.length !== 1) return {};
	let t = Y(e[0]);
	return t ? { [t]: !0 } : {};
}
function ir(e, t) {
	let n = t?.sources?.find((t) => t.source_id === e.source_id)?.defaults || {};
	return {
		...e,
		record_ids: [],
		audience: n.audience || "public",
		disable_recursion: n.disable_recursion === !0,
		entry_overrides: n.entry_overrides ? JSON.parse(JSON.stringify(n.entry_overrides)) : {}
	};
}
function ar() {
	return /* @__PURE__ */ I("svg", {
		className: "st-book-card-chevron",
		viewBox: "0 0 12 12",
		width: "12",
		height: "12",
		"aria-hidden": "true",
		children: /* @__PURE__ */ I("path", {
			d: "M4.2 2.5L7.8 6L4.2 9.5",
			fill: "none",
			stroke: "currentColor",
			strokeWidth: "1.6",
			strokeLinecap: "round",
			strokeLinejoin: "round"
		})
	});
}
function or() {
	return /* @__PURE__ */ I("svg", {
		className: "st-icon-warn",
		viewBox: "0 0 16 16",
		width: "14",
		height: "14",
		"aria-hidden": "true",
		children: [
			/* @__PURE__ */ I("path", {
				d: "M8 2.2L14.3 13.2H1.7L8 2.2Z",
				fill: "none",
				stroke: "currentColor",
				strokeWidth: "1.5",
				strokeLinejoin: "round"
			}),
			/* @__PURE__ */ I("path", {
				d: "M8 6.3V9.6",
				stroke: "currentColor",
				strokeWidth: "1.5",
				strokeLinecap: "round"
			}),
			/* @__PURE__ */ I("circle", {
				cx: "8",
				cy: "11.5",
				r: "0.8",
				fill: "currentColor"
			})
		]
	});
}
function sr() {
	return /* @__PURE__ */ I("svg", {
		viewBox: "0 0 12 12",
		width: "12",
		height: "12",
		"aria-hidden": "true",
		children: /* @__PURE__ */ I("path", {
			d: "M3 3L9 9M9 3L3 9",
			fill: "none",
			stroke: "currentColor",
			strokeWidth: "1.6",
			strokeLinecap: "round"
		})
	});
}
function cr({ state: t, controller: n, blocked: i, params: a, go: o }) {
	let s = t.view, c = JSON.stringify([s?.scope?.theater_id, s?.scope?.branch_id]), l = JSON.stringify(s?.selection || null), [u, d] = M(() => nr(s, t.userProfile)), [f, p] = M(!1), m = !!(i || f), [h, g] = M(null), [_, v] = M(""), [y, b] = M("all"), [x, C] = M(() => rr(nr(s, t.userProfile).books)), [w, T] = M(() => a?.preselect?.kind === "chat" || a?.preselect?.kind === "character"), [E, D] = M(0), k = j(/* @__PURE__ */ new Set()), A = j(/* @__PURE__ */ new Set()), N = j(/* @__PURE__ */ new Map()), P = j(/* @__PURE__ */ new Set()), F = j(null), L = j(null);
	L.current === null && (L.current = new Set((u.books || []).map(Y).filter(Boolean)));
	let R = j(c), z = j(l), B = j(""), V = j(null), H = j(!1), U = j(null), ee = j(0), W = Number(t.catalog?.limits?.max_record_characters) || Yn;
	S(() => {
		if (R.current !== c) {
			R.current = c, z.current = l, k.current.clear(), A.current.clear(), N.current.clear(), P.current.clear(), V.current = null, B.current = "", H.current = !1;
			let e = nr(s, t.userProfile);
			d(e), C(rr(e.books)), L.current = new Set((e.books || []).map(Y).filter(Boolean)), v(""), b("all"), g(null), T(a?.preselect?.kind === "chat" || a?.preselect?.kind === "character");
		} else if (z.current !== l) {
			z.current = l, N.current.clear();
			let e = nr(s, t.userProfile);
			d(e), L.current = new Set((e.books || []).map(Y).filter(Boolean));
		}
	}, [c, l]);
	let te = (e) => e ? t.catalog?.sources?.find((t) => t.source_id === e.source_id) : null, ne = (e) => {
		if (m) return;
		if (n.clearApplyPreview(), !e) {
			d((e) => ({
				...e,
				character: null
			}));
			return;
		}
		let r = J(e);
		A.current.delete(r);
		let i = Array.isArray(t.catalog?.sources), a = te(e), o = a?.defaults || {}, s = a?.summary?.embedded_entry_count ?? e.summary?.embedded_entry_count ?? 0, c = i && s > 0 && o.auto_character_book !== !1 && !$n(u, e);
		c && k.current.add(r), d((n) => {
			let r = c && !$n(n, e) ? [...n.books || [], ir(e, t.catalog)] : n.books;
			return {
				...n,
				character: e,
				books: r
			};
		}), n.loadDirectory(e.source_id, e.version);
	}, G = (e) => {
		if (!e || m) return;
		if ($n(u, e)) {
			let t = Y(e);
			t && C((e) => ({
				...e,
				[t]: !0
			}));
			return;
		}
		n.clearApplyPreview();
		let r = J(e);
		A.current.delete(r), k.current.add(r), d((n) => $n(n, e) ? n : {
			...n,
			books: [...n.books || [], ir(e, t.catalog)]
		}), n.loadDirectory(e.source_id, e.version);
	};
	S(() => {
		let e = a?.preselect;
		e && (e.kind === "chat" ? (n.clearApplyPreview(), T(!0), d((t) => ({
			...t,
			chat: {
				...e,
				start_line: "",
				end_line: "",
				include_hidden: !1
			}
		})), n.loadDirectory(e.source_id, e.version)) : e.kind === "character" ? (T(!0), ne(e)) : e.kind === "worldbook" && G(e));
	}, [JSON.stringify(a?.preselect)]);
	let K = (e) => {
		m || (n.clearApplyPreview(), d((t) => ({
			...t,
			...e
		})));
	}, re = (e) => {
		e && n.loadDirectory(e.source_id, e.version);
	}, ie = u.chat ? t.directories[J(u.chat)] : null, ae = u.character ? t.directories[J(u.character)] : null, oe = (ie?.data?.records || []).filter((e) => e.record_type === "chat_message"), se = (ae?.data?.records || []).filter((e) => e.record_type === "worldbook_entry"), q = oe.filter((e) => e.hidden === !0).length, X = Qn(oe), le = Number(u.chat?.start_line) || 0, ue = Number(u.chat?.end_line) || 0, de = u.chat ? oe.filter((e) => (e.character_count || 0) > Xn && (!le || !ue || e.source_line >= le && e.source_line <= ue)) : [], fe = (e) => t.directories[J(e)], pe = (u.books || []).reduce((e, t) => e + (t.record_ids?.length || 0), 0), Q = u.memory ? t.directories[J(u.memory)] : null;
	S(() => {
		s?.scope && s?.selection?.books?.length && n.loadWorldbookDebug?.();
	}, [
		s?.scope?.theater_id,
		s?.scope?.branch_id,
		s?.revision,
		s?.selection?.books?.length
	]), S(() => {
		u.chat?.source_id && (t.directories[J(u.chat)] || n.loadDirectory(u.chat.source_id, u.chat.version));
	}, [u.chat?.source_id, u.chat?.version]), S(() => {
		u.character?.source_id && (t.directories[J(u.character)] || n.loadDirectory(u.character.source_id, u.character.version));
	}, [u.character?.source_id, u.character?.version]), S(() => {
		if (!u.character || !Array.isArray(t.catalog?.sources) || ae?.status !== "ready" || !se.length) return;
		let e = J(u.character);
		if (A.current.has(e) || $n(u, u.character) || (te(u.character)?.defaults || {}).auto_character_book === !1) return;
		let n = s?.selection?.character;
		n && J(n) === e && Array.isArray(s?.selection?.books) || (k.current.add(e), d((e) => $n(e, u.character) ? e : {
			...e,
			books: [...e.books || [], ir(u.character, t.catalog)]
		}));
	}, [
		ae?.status,
		se.length,
		u.character?.source_id,
		u.character?.version,
		t.catalog
	]), S(() => {
		for (let e of u.books || []) e?.source_id && !t.directories[J(e)] && n.loadDirectory(e.source_id, e.version);
	}, [JSON.stringify((u.books || []).map((e) => [e.source_id, e.version]))]), S(() => {
		if (!k.current.size) return;
		let e = !1, t = (u.books || []).map((t) => {
			let n = J(t);
			if (!k.current.has(n)) return t;
			let r = fe(t);
			if (r?.status !== "ready") return t;
			k.current.delete(n), e = !0;
			let i = Number(r.data?.max_record_characters) || W, a = te(t)?.defaults || {}, o = new Set(a.disabled_record_ids || []), s = (r.data?.records || []).filter((e) => e.record_type === "worldbook_entry").filter((e) => tr(e) && (e.character_count || 0) <= i && !o.has(e.record_id)).map((e) => e.record_id), c = new Set(s), l = er(Object.fromEntries(Object.entries({
				...a.entry_overrides || {},
				...t.entry_overrides || {}
			}).filter(([e]) => c.has(e))));
			return {
				...t,
				audience: t.audience || a.audience || "public",
				disable_recursion: typeof t.disable_recursion == "boolean" ? t.disable_recursion : a.disable_recursion === !0,
				record_ids: s,
				entry_overrides: l
			};
		});
		e && d((e) => ({
			...e,
			books: t
		}));
	}, [
		t.directories,
		u.books,
		W
	]), S(() => {
		let e = a?.workbench;
		if (!e || F.current === e) return;
		let t = (u.books || []).findIndex((e) => fe(e)?.status === "ready" && (fe(e)?.data?.records || []).some((e) => e.record_type === "worldbook_entry"));
		t < 0 || (F.current = e, g(t));
	}, [
		a?.workbench,
		t.directories,
		u.books
	]), S(() => {
		if (!u.chat || !X.length) return;
		let e = J(u.chat);
		P.current.has(e) || (P.current.add(e), !(u.chat.start_line || u.chat.end_line) && d((e) => e.chat ? {
			...e,
			chat: {
				...e.chat,
				start_line: Math.min(...X),
				end_line: Math.max(...X)
			}
		} : e));
	}, [ie?.status, JSON.stringify(u.chat)]), S(() => {
		let e = (u.books || []).map(Y).filter(Boolean), t = L.current || /* @__PURE__ */ new Set(), n = e.filter((e) => !t.has(e));
		L.current = new Set(e), n.length === 1 ? C({ [n[0]]: !0 }) : n.length > 1 && t.size === 0 && C(rr(u.books || []));
	}, [(u.books || []).map(Y).join("|")]);
	let $ = O(() => {
		let e = /* @__PURE__ */ new Map(), n = /* @__PURE__ */ new Map();
		for (let r of t.worldbookDebug?.worldbook || []) {
			let t = r?.source_id || r?.source?.source_id;
			t && r?.record_id ? e.set(`${t}:${r.record_id}`, r) : !t && r?.record_id && !n.has(r.record_id) && n.set(r.record_id, r);
		}
		return {
			scoped: e,
			unscoped: n
		};
	}, [t.worldbookDebug]), me = O(() => Se({
		books: u.books,
		directories: t.directories,
		catalog: t.catalog,
		character: u.character
	}), [
		u.books,
		t.directories,
		t.catalog,
		u.character
	]), he = O(() => nr(s, t.userProfile), [s?.selection, t.userProfile]), ge = O(() => je(u, he, t.catalog), [
		u,
		he,
		t.catalog
	]), _e = _.trim().toLowerCase(), ye = (u.books || []).map((e) => `${J(e)}:${t.directories[J(e)]?.status || ""}`).join("|"), Ce = O(() => {
		let e = 0, n = 0, r = 0, i = 0, a = 0, o = (u.books || []).map((o, s) => {
			let c = Y(o), l = t.directories[J(o)], d = Number(l?.data?.max_record_characters) || W, f = (l?.data?.records || []).filter((e) => e.record_type === "worldbook_entry"), p = f.filter((e) => (e.character_count || 0) > d), m = f.filter((e) => (e.character_count || 0) <= d), h = new Set(p.map((e) => e.record_id)), g = new Set(o.record_ids || []), v = t.catalog?.sources?.find((e) => e.source_id === o.source_id)?.kind || (u.character?.source_id === o.source_id ? "character" : "worldbook"), b = Z(t.catalog, o, "未命名世界书"), x = o.audience || "public", S = me.byBook[s] || {
				conflictRecordIds: /* @__PURE__ */ new Set(),
				conflictCount: 0,
				peersByRecordId: /* @__PURE__ */ new Map()
			}, C = 0, w = 0, T = 0, E = 0, D = 0, O = [], k = [];
			for (let e of f) {
				let t = e.record_id, n = g.has(t), r = $.scoped.get(`${o.source_id}:${t}`) || $.unscoped.get(t) || null, i = He(e, r, n, x), a = S.conflictRecordIds.has(t), s = S.peersByRecordId.get(t) || [], c = ve(e), l = be(e);
				n && (E += 1, T += Number(e.character_count || 0), i.code === "constant" ? C += 1 : i.code === "hit" && (w += 1));
				let u = _e.replace(/\s+/g, " "), d = !u || c.toLowerCase().includes(u) || l.some((e) => e.toLowerCase().includes(u)) || String(e.text || "").replace(/\s+/g, " ").toLowerCase().includes(u);
				d && (D += 1);
				let f = y === "all" || y === "enabled" && n || y === "active" && (i.code === "constant" || i.code === "hit") || y === "disabled" && !n || y === "conflict" && a, p = {
					record: e,
					id: t,
					checked: n,
					debugRow: r,
					badge: i,
					isConflict: a,
					conflictPeers: s,
					entryName: c,
					keys: l,
					snippet: _e || a ? xe(e.text, _.trim(), 76) : null,
					matchesSearch: d,
					matchesFilter: f
				};
				O.push(p), d && f && k.push(p);
			}
			return l?.status === "ready" ? (e += f.length, n += E, r += C + w, i += f.length - E, a += T) : (E = o.record_ids?.length || 0, n += E), {
				book: o,
				index: s,
				bookRef: c,
				entry: l,
				bookLimit: d,
				records: f,
				oversized: p,
				usable: m,
				oversizedIds: h,
				selectedSet: g,
				bookKind: v,
				bookName: b,
				audience: x,
				bookConflicts: S,
				constantCount: C,
				hitCount: w,
				selectedChars: T,
				selectedCount: E,
				searchMatchCount: D,
				rows: O,
				visibleRows: k
			};
		});
		return {
			books: o,
			totalBooks: o.length,
			totalEntries: e,
			totalEnabled: n,
			totalActive: r,
			totalDisabled: i,
			totalChars: a
		};
	}, [
		u.books,
		u.character,
		t.directories,
		t.catalog,
		W,
		me,
		$,
		_e,
		_,
		y
	]);
	if (S(() => {
		let e = B.current;
		if (B.current = _e, H.current) H.current = !1;
		else if (_e) {
			!e && V.current === null && (V.current = x);
			let t = {};
			for (let e of Ce.books) e.visibleRows.length > 0 && (t[e.bookRef] = !0);
			C(t);
		} else if (e) {
			if (y === "all") {
				let e = V.current;
				V.current = null, C(e || rr(u.books || []));
			} else {
				let e = {};
				for (let t of Ce.books) t.visibleRows.length > 0 && (e[t.bookRef] = !0);
				C(e);
			}
		}
	}, [_e, ye]), S(() => {
		if (!t.applyPreview || E <= ee.current) return;
		ee.current = E;
		let e = U.current;
		if (!e || typeof e.scrollIntoView != "function") return;
		let n = typeof window < "u" && typeof window.matchMedia == "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
		((typeof e.querySelector == "function" ? e.querySelector(".st-apply-preview > .st-actions:last-child") || e.querySelector(".st-apply-preview") : null) || e).scrollIntoView({
			behavior: n ? "auto" : "smooth",
			block: "nearest"
		});
	}, [t.applyPreview, E]), !s) return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [/* @__PURE__ */ I("p", {
			className: "st-note",
			children: "还没有打开小剧场。先在「资料库」新建一个，或者打开已有的。"
		}), /* @__PURE__ */ I("button", {
			type: "button",
			className: "button",
			onClick: () => o("home"),
			children: "返回资料库"
		})]
	});
	let we = [
		u.chat,
		u.character,
		...u.books || [],
		u.memory
	].filter(Boolean), Te = u.chat && (!u.chat.start_line || !u.chat.end_line), Ee = (u.books || []).flatMap((e) => {
		let t = fe(e), n = Number(t?.data?.max_record_characters) || W, r = (t?.data?.records || []).filter((e) => e.record_type === "worldbook_entry"), i = new Map(r.map((e) => [e.record_id, e]));
		return (e.record_ids || []).map((e) => i.get(e)).filter((e) => e && (e.character_count || 0) > n);
	}), De = (u.books || []).filter((e) => k.current.has(J(e))), Oe = De.some((e) => fe(e)?.status === "error"), ke = De.some((e) => fe(e)?.status !== "ready"), Ae = s ? t.pending || t.loading || f ? "正在处理上一项" : i ? "当前有请求或生成正在进行" : ie?.status === "loading" ? "正在读取聊天记录…" : Oe ? "新增世界书目录读取失败，请先重试或移出本书" : ke ? "正在读取新增世界书条目，请稍候…" : Te ? "填写从第几行到第几行" : de.length ? `所选聊天范围包含 ${de.length} 条超过 ${Xn.toLocaleString()} 字的聊天消息，请缩小范围` : Ee.length ? `有 ${Ee.length} 条世界书条目超过 ${W.toLocaleString()} 字上限，请先取消勾选` : we.length ? "" : "至少选一份聊天记录、角色卡或世界书" : "先新建或打开小剧场", Me = (u.books || []).map((e) => ({
		...e,
		audience: e.audience || "public",
		disable_recursion: e.disable_recursion === !0,
		entry_overrides: er(e.entry_overrides)
	})), Fe = () => ({
		...u,
		books: Me
	}), Le = t.applyPreview?.director_request_id ? t.applyPreview : null, Re = async () => {
		if (!(Ae || m)) {
			p(!0);
			try {
				(await n.adoptSelection(Fe()))?.status === "needs-acknowledgement" && D((e) => e + 1);
			} finally {
				p(!1);
			}
		}
	}, ze = async () => {
		m || !we.length || ke || Oe || await n.previewSelection(Fe()) && D((e) => e + 1);
	}, Be = () => {
		if (m) return;
		n.clearApplyPreview(), N.current.clear();
		let e = nr(s, t.userProfile);
		d(e), C(rr(e.books)), L.current = new Set((e.books || []).map(Y).filter(Boolean));
	}, Ve = () => {
		X.length && K({ chat: {
			...u.chat,
			start_line: Math.min(...X),
			end_line: Math.max(...X)
		} });
	}, Ue = (e) => {
		C((t) => ({
			...t,
			[e]: !t[e]
		}));
	}, We = () => {
		let e = {};
		for (let t of Ce.books) e[t.bookRef] = !0;
		C(e);
	}, Ge = () => {
		C({});
	}, Ke = (e) => {
		if (e === y) return;
		if (e === "all") {
			if (b("all"), !_e) {
				let e = V.current;
				V.current = null, e && C(e);
			}
			return;
		}
		!_e && y === "all" && V.current === null && (V.current = x), b(e);
		let t = {};
		for (let n of Ce.books) n.rows.filter((t) => t.matchesSearch ? e === "enabled" ? t.checked : e === "active" ? t.badge.code === "constant" || t.badge.code === "hit" : e === "disabled" ? !t.checked : e !== "conflict" || t.isConflict : !1).length > 0 && (t[n.bookRef] = !0);
		C(t);
	}, qe = (e) => {
		!_e && y === "all" && V.current === null && (V.current = x), _e && (H.current = !0, v("")), b("conflict"), C({ [e]: !0 });
	}, Je = (e) => {
		!_e && y === "all" && V.current === null && (V.current = x), _e && (H.current = !0, v("")), b("conflict");
		let t = {};
		for (let n of e) n.charBookRef && (t[n.charBookRef] = !0), n.wbBookRef && (t[n.wbBookRef] = !0);
		C(t);
	}, Ye = async (e) => {
		if (!(!Le?.director_request_id || i || f)) {
			p(!0);
			try {
				if (await n.adoptDirectorCandidate(Le.director_request_id, { persistDefaults: e })) {
					let e = nr(n.getSnapshot().view || s, t.userProfile);
					N.current.clear(), A.current.clear(), d(e), C(rr(e.books)), L.current = new Set((e.books || []).map(Y).filter(Boolean));
				}
			} finally {
				p(!1);
			}
		}
	}, Xe = (e) => {
		if (m) return;
		let { book: t, index: n, bookRef: r, usable: i } = e, a = t.record_ids || [];
		if (a.length > 0) {
			N.current.set(r, {
				ids: [...a],
				overrides: t.entry_overrides ? JSON.parse(JSON.stringify(t.entry_overrides)) : {}
			}), K({ books: u.books.map((e, t) => t === n ? {
				...e,
				record_ids: [],
				entry_overrides: {}
			} : e) });
			return;
		}
		let o = new Set(i.map((e) => e.record_id)), s = new Set(te(t)?.defaults?.disabled_record_ids || []), c = N.current.get(r);
		N.current.delete(r);
		let l = c ? c.ids.filter((e) => o.has(e)) : [];
		l.length || (l = i.filter((e) => tr(e) && !s.has(e.record_id)).map((e) => e.record_id), l.length || (l = i.filter(tr).map((e) => e.record_id)), l.length || (l = i.map((e) => e.record_id)));
		let d = new Set(l), f = c?.overrides ? er(Object.fromEntries(Object.entries(c.overrides).filter(([e]) => d.has(e)))) : {};
		K({ books: u.books.map((e, t) => t === n ? {
			...e,
			record_ids: l,
			entry_overrides: f
		} : e) });
	}, Ze = (e) => e === "all" ? Ce.totalEntries : e === "enabled" ? Ce.totalEnabled : e === "active" ? Ce.totalActive : e === "disabled" ? Ce.totalDisabled : e === "conflict" ? me.totalConflictEntries : 0, Qe = u.chat ? `聊天：第 ${u.chat.start_line || "?"}–${u.chat.end_line || "?"} 行` : "聊天：未接", $e = u.character ? `角色：${Z(t.catalog, u.character, "角色卡")}` : "角色：未选", et = u.memory ? `旧记忆：${u.memory.page_ids?.length || 0} 页` : "旧记忆：未接", tt = !!_e || y !== "all", nt = !!Ae || m || !ge.isFirstAdopt && !ge.isDirty;
	return /* @__PURE__ */ I("div", {
		className: "st-page st-adopt",
		children: [
			Le && /* @__PURE__ */ I("div", {
				className: "st-director-preview-banner",
				role: "status",
				children: [/* @__PURE__ */ I("div", { children: [/* @__PURE__ */ I("strong", { children: "正在检查导演建议的完整预览" }), /* @__PURE__ */ I("p", {
					className: "st-note",
					children: "当前不会改动分支设置；可直接应用此导演建议，或核对下方调整。"
				})] }), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "button primary small",
							disabled: i || f,
							onClick: () => Ye(!1),
							children: "仅应用到本剧场"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "button small",
							disabled: i || f,
							onClick: () => Ye(!0),
							children: "应用并存为全局默认"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							onClick: () => n.clearApplyPreview(),
							children: "关闭预览"
						})
					]
				})]
			}),
			/* @__PURE__ */ I("section", {
				className: "st-wb-workspace",
				"aria-label": "世界书管理",
				children: [
					u.character && se.length > 0 && !$n(u, u.character) && (() => {
						let e = A.current.has(J(u.character));
						return /* @__PURE__ */ I("div", {
							className: "st-wb-char-remount",
							role: "status",
							children: [/* @__PURE__ */ I("span", { children: e ? `当前角色卡带有 ${se.length} 条内嵌世界书（已移出列表）` : `当前角色卡带有 ${se.length} 条内嵌世界书（尚未启用）` }), /* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								disabled: m,
								onClick: () => G(u.character),
								children: e ? "重新挂载角色卡内嵌世界书" : "挂载角色卡内嵌世界书"
							})]
						});
					})(),
					/* @__PURE__ */ I("div", {
						className: "st-wb-workspace-head",
						children: [/* @__PURE__ */ I(Xt, {
							catalog: t.catalog,
							kinds: ["worldbook"],
							label: "加入世界书",
							value: null,
							onChange: G
						}), /* @__PURE__ */ I("div", {
							className: "st-wb-workspace-actions",
							children: [/* @__PURE__ */ I("span", {
								className: "st-wb-workspace-stats",
								children: [
									Ce.totalBooks,
									" 本 · 已启 ",
									pe,
									" 条",
									Ce.totalChars > 0 ? ` · 约 ${Ce.totalChars.toLocaleString()} 字` : ""
								]
							}), Ce.totalBooks >= 1 && /* @__PURE__ */ I("div", {
								className: "st-actions",
								children: [/* @__PURE__ */ I("button", {
									type: "button",
									className: "text-button",
									onClick: We,
									children: "全部展开"
								}), /* @__PURE__ */ I("button", {
									type: "button",
									className: "text-button",
									onClick: Ge,
									children: "全部收起"
								})]
							})]
						})]
					}),
					Ce.totalBooks > 0 && /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("div", {
						className: "st-wb-search-row",
						children: /* @__PURE__ */ I("div", {
							className: "st-wb-search-input-wrap",
							children: [/* @__PURE__ */ I("input", {
								type: "text",
								"aria-label": "搜索世界书条目",
								value: _,
								onChange: (e) => v(e.target.value),
								placeholder: "搜条目名、关键词或正文（如 状态栏 / English）…"
							}), _ && /* @__PURE__ */ I("button", {
								type: "button",
								className: "st-wb-search-clear",
								"aria-label": "清空搜索",
								onClick: () => v(""),
								children: /* @__PURE__ */ I(sr, {})
							})]
						})
					}), /* @__PURE__ */ I("div", {
						className: "st-wb-filter-pills",
						role: "group",
						"aria-label": "筛选世界书条目",
						children: Pe.map((e) => {
							let t = Ze(e.id);
							return /* @__PURE__ */ I("button", {
								type: "button",
								"aria-pressed": y === e.id,
								className: `st-wb-filter-pill${e.id === "conflict" && t > 0 ? " is-conflict" : ""}`,
								onClick: () => Ke(e.id),
								children: [e.label, t > 0 || e.id === "all" ? ` (${t})` : ""]
							}, e.id);
						})
					})] }),
					me.overlapPairs.length > 0 && /* @__PURE__ */ I("div", {
						className: "st-wb-overlap-banner",
						role: "status",
						children: [/* @__PURE__ */ I("div", {
							className: "st-wb-overlap-copy",
							children: [/* @__PURE__ */ I(or, {}), /* @__PURE__ */ I("div", { children: me.overlapPairs.map((e) => /* @__PURE__ */ I("p", { children: [
								"检测到《",
								e.charBookName,
								"》（",
								Ne.character,
								"）与《",
								e.wbBookName,
								"》（",
								Ne.worldbook,
								"）有 ",
								e.overlapCount,
								" 条重名条目，建议只保留其中一本。"
							] }, `${e.charBookRef}:${e.wbBookRef}`)) })]
						}), /* @__PURE__ */ I("div", {
							className: "st-actions",
							children: y === "conflict" ? /* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								onClick: () => Ke("all"),
								children: "显示全部条目"
							}) : /* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								onClick: () => Je(me.overlapPairs),
								children: "仅看重名冲突"
							})
						})]
					}),
					Ce.books.length > 0 ? /* @__PURE__ */ I("div", {
						className: "st-book-cards",
						children: Ce.books.map((e) => {
							let { book: t, index: i, bookRef: a, entry: o, bookLimit: s, records: c, oversized: l, usable: d, oversizedIds: f, selectedSet: p, bookKind: h, bookName: _, audience: v, bookConflicts: y, constantCount: b, hitCount: S, selectedChars: C, selectedCount: w, visibleRows: T } = e, E = !!x[a], D = y.conflictCount, O = "";
							return o?.status === "ready" ? (O = `已启 ${w} / ${c.length} 条 · 常驻 ${b} / 本轮命中 ${S} · 已启约 ${C.toLocaleString()} 字`, tt && (O += ` · 命中 ${T.length} / ${c.length} 条`)) : O = o?.status === "error" ? `读取失败：${o.error || "请点击重试读取"}` : `正在读取条目…（已选 ${w} 条）`, /* @__PURE__ */ I("section", {
								className: `st-book-card${E ? " is-expanded" : ""}${D > 0 ? " has-conflicts" : ""}`,
								children: [/* @__PURE__ */ I("div", {
									className: "st-book-card-head",
									children: [/* @__PURE__ */ I("button", {
										type: "button",
										className: "st-book-card-toggle",
										"aria-expanded": E,
										onClick: () => Ue(a),
										children: [/* @__PURE__ */ I("span", {
											className: "st-book-card-title-row",
											children: [
												/* @__PURE__ */ I(ar, {}),
												/* @__PURE__ */ I("span", {
													className: `st-book-kind is-${h}`,
													children: Ne[h] || Ne.worldbook
												}),
												/* @__PURE__ */ I("strong", {
													className: "st-book-card-title",
													children: [
														_,
														" · v",
														t.version
													]
												}),
												v !== "public" && /* @__PURE__ */ I("span", {
													className: "st-book-audience-tag",
													children: Ie[v] || v
												}),
												t.disable_recursion === !0 && /* @__PURE__ */ I("span", {
													className: "st-book-audience-tag is-recursion-off",
													children: "已关递归"
												})
											]
										}), /* @__PURE__ */ I("span", {
											className: "st-book-card-summary",
											children: O
										})]
									}), /* @__PURE__ */ I("div", {
										className: "st-book-card-head-actions",
										children: [
											D > 0 && /* @__PURE__ */ I("button", {
												type: "button",
												className: "st-conflict-pill",
												title: "筛选并展开本书重名冲突条目",
												onClick: () => qe(a),
												children: [/* @__PURE__ */ I(or, {}), /* @__PURE__ */ I("span", { children: [D, " 条重名冲突"] })]
											}),
											o?.status === "ready" && d.length > 0 && /* @__PURE__ */ I("button", {
												type: "button",
												className: "button small",
												disabled: m,
												onClick: () => Xe(e),
												children: w > 0 ? "停用全书" : "启用"
											}),
											o?.status === "error" && /* @__PURE__ */ I("button", {
												type: "button",
												className: "button small",
												onClick: () => n.loadDirectory(t.source_id, t.version, { force: !0 }),
												children: "重试读取"
											})
										]
									})]
								}), E && /* @__PURE__ */ I("div", {
									className: "st-book-card-body",
									children: [
										/* @__PURE__ */ I("div", {
											className: "st-book-subbar",
											children: [/* @__PURE__ */ I("div", {
												className: "st-book-subbar-controls",
												children: [/* @__PURE__ */ I("label", {
													className: "st-field st-book-audience",
													children: ["谁能看到", /* @__PURE__ */ I("select", {
														value: v,
														disabled: m,
														onChange: (e) => K({ books: u.books.map((t, n) => n === i ? {
															...t,
															audience: e.target.value
														} : t) }),
														children: Object.entries(Ie).map(([e, t]) => /* @__PURE__ */ I("option", {
															value: e,
															children: t
														}, e))
													})]
												}), /* @__PURE__ */ I("label", {
													className: "st-check st-book-recursion-toggle",
													title: "开启后，本书条目既不会触发其他条目，也不会被其他条目递归触发（仅常驻和聊天主关键词生效）",
													children: [/* @__PURE__ */ I("input", {
														type: "checkbox",
														checked: t.disable_recursion === !0,
														disabled: m,
														"aria-label": `${_} 关闭本书递归`,
														onChange: (e) => K({ books: u.books.map((t, n) => n === i ? {
															...t,
															disable_recursion: e.target.checked
														} : t) })
													}), /* @__PURE__ */ I("span", { children: "关闭本书递归" })]
												})]
											}), /* @__PURE__ */ I("div", {
												className: "st-book-subbar-actions",
												children: [o?.status === "ready" && c.length > 0 && /* @__PURE__ */ I(r, { children: [
													/* @__PURE__ */ I("button", {
														type: "button",
														className: "text-button",
														disabled: m,
														onClick: () => {
															let e = new Set(te(t)?.defaults?.disabled_record_ids || []), n = d.filter((t) => tr(t) && !e.has(t.record_id)).map((e) => e.record_id), r = new Set(n), a = er(Object.fromEntries(Object.entries(t.entry_overrides || {}).filter(([e]) => r.has(e))));
															K({ books: u.books.map((e, t) => t === i ? {
																...e,
																record_ids: n,
																entry_overrides: a
															} : e) });
														},
														children: "仅选默认启用"
													}),
													/* @__PURE__ */ I("button", {
														type: "button",
														className: "text-button",
														disabled: m,
														onClick: () => K({ books: u.books.map((e, t) => t === i ? {
															...e,
															record_ids: d.map((e) => e.record_id)
														} : e) }),
														children: [
															"全选 ",
															d.length,
															" 条"
														]
													}),
													/* @__PURE__ */ I("button", {
														type: "button",
														className: "text-button",
														disabled: m,
														onClick: () => {
															N.current.delete(a), K({ books: u.books.map((e, t) => t === i ? {
																...e,
																record_ids: [],
																entry_overrides: {}
															} : e) });
														},
														children: "清空勾选"
													}),
													/* @__PURE__ */ I("button", {
														type: "button",
														className: "button small",
														disabled: m,
														onClick: () => g(i),
														children: "批量调整窗口"
													}),
													/* @__PURE__ */ I("button", {
														type: "button",
														className: "button small",
														disabled: o?.status !== "ready" || m,
														onClick: () => n.saveSourceDefaults({
															source_id: t.source_id,
															kind: h,
															defaults: h === "character" ? {
																auto_character_book: !0,
																disable_recursion: t.disable_recursion === !0,
																disabled_record_ids: c.map((e) => e.record_id).filter((e) => !p.has(e)),
																entry_overrides: er(t.entry_overrides)
															} : {
																audience: v,
																disable_recursion: t.disable_recursion === !0,
																disabled_record_ids: c.map((e) => e.record_id).filter((e) => !p.has(e)),
																entry_overrides: er(t.entry_overrides)
															}
														}),
														children: "存为该书默认"
													})
												] }), /* @__PURE__ */ I("button", {
													type: "button",
													className: "text-button danger",
													disabled: m,
													onClick: () => {
														let e = J(t);
														k.current.delete(e), A.current.add(e), N.current.delete(a), K({ books: u.books.filter((e, t) => t !== i) });
													},
													children: "移出本书"
												})]
											})]
										}),
										(!o || o.status === "loading") && /* @__PURE__ */ I("p", {
											className: "st-note",
											role: "status",
											children: "正在读取世界书条目…"
										}),
										o?.status === "error" && /* @__PURE__ */ I("p", {
											className: "st-note st-warning",
											role: "alert",
											children: ["读取条目失败：", o.error || "请点击上方「重试读取」。"]
										}),
										o?.status === "ready" && l.length > 0 && /* @__PURE__ */ I("p", {
											className: "st-note st-warning",
											children: [
												"超过 ",
												s.toLocaleString(),
												" 字，无法采用：",
												l.map((e) => `${e.comment || e.name || e.record_id}（${e.character_count} 字）`).join("、"),
												"。请在来源里拆分或缩小后再选。"
											]
										}),
										o?.status === "ready" && (c.length > 0 ? T.length > 0 ? /* @__PURE__ */ I("ul", {
											className: "st-wb-inline-list",
											children: T.map((e) => {
												let { record: n, id: r, checked: a, badge: o, isConflict: s, conflictPeers: c, entryName: l, keys: d, snippet: p } = e, h = t.entry_overrides?.[r] || {}, g = n.source_settings?.depth ?? n.depth ?? 4;
												return /* @__PURE__ */ I("li", {
													className: `st-wb-inline-row${a ? "" : " is-unchecked"}${s ? " is-conflict" : ""}`,
													children: [/* @__PURE__ */ I("div", {
														className: "st-wb-inline-main",
														children: [
															/* @__PURE__ */ I("label", {
																className: "st-wb-inline-check",
																children: [/* @__PURE__ */ I("input", {
																	type: "checkbox",
																	checked: a,
																	disabled: m,
																	"aria-label": `启用 ${l}`,
																	onChange: () => {
																		if (!a && f.has(r)) return;
																		let e = { ...t.entry_overrides || {} };
																		a && delete e[r];
																		let n = a ? (t.record_ids || []).filter((e) => e !== r) : [...t.record_ids || [], r];
																		K({ books: u.books.map((t, r) => r === i ? {
																			...t,
																			record_ids: n,
																			entry_overrides: e
																		} : t) });
																	}
																}), /* @__PURE__ */ I("span", {
																	className: "st-wb-inline-name",
																	children: l
																})]
															}),
															/* @__PURE__ */ I("span", {
																className: `st-wb-light is-${o.tone}`,
																title: o.detail,
																children: o.label
															}),
															s && /* @__PURE__ */ I("span", {
																className: "st-wb-conflict-badge",
																children: "重名冲突"
															}),
															/* @__PURE__ */ I("label", {
																className: "st-depth-inline",
																children: [/* @__PURE__ */ I("span", { children: "深度 @D" }), /* @__PURE__ */ I("input", {
																	type: "number",
																	min: "0",
																	step: "1",
																	"aria-label": `${l} 深度 @D`,
																	placeholder: String(g),
																	value: h.depth ?? "",
																	disabled: !a || m,
																	onChange: (e) => {
																		let n = e.target.value, a = { ...t.entry_overrides?.[r] || {} };
																		n === "" ? delete a.depth : (a.depth = Number(n), a.position = 4);
																		let o = { ...t.entry_overrides || {} };
																		Object.keys(a).length ? o[r] = a : delete o[r], K({ books: u.books.map((e, t) => t === i ? {
																			...e,
																			entry_overrides: o
																		} : e) });
																	}
																})]
															})
														]
													}), /* @__PURE__ */ I("div", {
														className: "st-wb-inline-meta",
														children: [
															/* @__PURE__ */ I("small", { children: [
																n.character_count || 0,
																" 字",
																d.length ? ` · 关键词：${d.slice(0, 5).join("、")}${d.length > 5 ? " 等" : ""}` : "",
																o.detail ? ` · ${o.detail}` : "",
																h.prevent_recursion == null ? "" : ` · 防递归：${h.prevent_recursion ? "是" : "否"}`,
																h.exclude_recursion == null ? "" : ` · 不被递归：${h.exclude_recursion ? "是" : "否"}`
															] }),
															s && c.length > 0 && /* @__PURE__ */ I("p", {
																className: "st-wb-conflict-peers",
																children: ["同时启用于：", c.map((e) => `《${e.bookName}》`).join("、")]
															}),
															p && (p.matchedInText || s) && /* @__PURE__ */ I("p", {
																className: "st-wb-snippet",
																title: `${p.prefix}${p.before}${p.match}${p.after}${p.suffix}`,
																children: [
																	p.prefix,
																	p.before,
																	p.match && /* @__PURE__ */ I("mark", {
																		className: "st-wb-snippet-hit",
																		children: p.match
																	}),
																	p.after,
																	p.suffix
																]
															}),
															n.text != null && /* @__PURE__ */ I("details", {
																className: "st-wb-inline-text",
																children: [/* @__PURE__ */ I("summary", { children: "看条目内容" }), /* @__PURE__ */ I("pre", { children: n.text })]
															})
														]
													})]
												}, r);
											})
										}) : /* @__PURE__ */ I("p", {
											className: "st-note",
											children: "当前搜索或筛选条件下没有匹配的条目。"
										}) : /* @__PURE__ */ I("p", {
											className: "st-note",
											children: "这份世界书没有条目。"
										}))
									]
								})]
							}, a);
						})
					}) : /* @__PURE__ */ I("p", {
						className: "st-note",
						children: "还没有挂载世界书；可点击上方「加入世界书」，或在下方选择带内嵌世界书的角色卡。"
					})
				]
			}),
			/* @__PURE__ */ I("details", {
				className: "st-block st-secondary-group",
				open: w,
				onToggle: (e) => T(e.currentTarget.open),
				children: [/* @__PURE__ */ I("summary", { children: ["基础接续与角色设置（低频） ", /* @__PURE__ */ I("small", { children: [
					Qe,
					" · ",
					$e,
					" · ",
					et
				] })] }), /* @__PURE__ */ I("div", {
					className: "st-secondary-body",
					children: [
						/* @__PURE__ */ I("details", {
							className: "st-block",
							children: [
								/* @__PURE__ */ I("summary", { children: ["从哪里接 ", u.chat ? /* @__PURE__ */ I("small", { children: [
									"第 ",
									u.chat.start_line || "?",
									"–",
									u.chat.end_line || "?",
									" 行 · 隐藏 ",
									q,
									" 条"
								] }) : /* @__PURE__ */ I("small", { children: "还没选" })] }),
								/* @__PURE__ */ I(Xt, {
									catalog: t.catalog,
									kinds: ["chat"],
									label: "聊天记录",
									value: u.chat,
									onChange: (e) => {
										K({ chat: e ? {
											...e,
											start_line: "",
											end_line: "",
											include_hidden: !1
										} : null }), re(e);
									}
								}),
								u.chat && /* @__PURE__ */ I(r, { children: [
									ie?.status === "loading" && /* @__PURE__ */ I("p", {
										className: "st-note",
										role: "status",
										children: "正在读取聊天记录…"
									}),
									ie?.data && /* @__PURE__ */ I("p", {
										className: "st-note",
										children: [
											"共 ",
											oe.length,
											" 条，其中 ",
											q,
											" 条是隐藏的。"
										]
									}),
									/* @__PURE__ */ I("div", {
										className: "st-fields-two",
										children: [/* @__PURE__ */ I("label", {
											className: "st-field",
											children: ["从第几行接", /* @__PURE__ */ I("input", {
												type: "number",
												min: "1",
												disabled: m,
												value: u.chat.start_line ?? "",
												onChange: (e) => K({ chat: {
													...u.chat,
													start_line: Number(e.target.value) || ""
												} })
											})]
										}), /* @__PURE__ */ I("label", {
											className: "st-field",
											children: ["接到第几行", /* @__PURE__ */ I("input", {
												type: "number",
												min: "1",
												disabled: m,
												value: u.chat.end_line ?? "",
												onChange: (e) => K({ chat: {
													...u.chat,
													end_line: Number(e.target.value) || ""
												} })
											})]
										})]
									}),
									X.length > 0 && /* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										disabled: m,
										onClick: Ve,
										children: [
											"用全部可见消息（",
											Math.min(...X),
											"–",
											Math.max(...X),
											"）"
										]
									}),
									de.length > 0 && /* @__PURE__ */ I("div", {
										className: "st-oversize",
										children: [/* @__PURE__ */ I("p", {
											className: "st-note st-warning",
											children: [
												"所选范围有超过 ",
												Xn.toLocaleString(),
												" 字的聊天消息：",
												de.map((e) => `第 ${e.source_line} 行（${e.name || "未知"}，${e.character_count} 字）`).join("、"),
												"。请缩小范围，避开这些行。"
											]
										}), /* @__PURE__ */ I("div", {
											className: "st-actions",
											children: de.map((t) => {
												let n = t.source_line;
												return /* @__PURE__ */ I(e.Fragment, { children: [
													n === ue && ue > le && /* @__PURE__ */ I("button", {
														type: "button",
														className: "text-button",
														disabled: m,
														onClick: () => K({ chat: {
															...u.chat,
															end_line: n - 1
														} }),
														children: ["结束行改为 ", n - 1]
													}),
													n === le && le < ue && /* @__PURE__ */ I("button", {
														type: "button",
														className: "text-button",
														disabled: m,
														onClick: () => K({ chat: {
															...u.chat,
															start_line: n + 1
														} }),
														children: ["开始行改为 ", n + 1]
													}),
													n > le && n < ue && /* @__PURE__ */ I("span", {
														className: "st-note",
														children: [
															"第 ",
															n,
															" 行在范围中间，需要拆成两段接续。"
														]
													})
												] }, n);
											})
										})]
									}),
									/* @__PURE__ */ I("label", {
										className: "st-check",
										children: [/* @__PURE__ */ I("input", {
											type: "checkbox",
											disabled: m,
											checked: u.chat.include_hidden === !0,
											onChange: (e) => K({ chat: {
												...u.chat,
												include_hidden: e.target.checked
											} })
										}), /* @__PURE__ */ I("span", { children: "把隐藏的旧消息也带过去" })]
									}),
									!u.chat.include_hidden && q > 0 && /* @__PURE__ */ I("p", {
										className: "st-note",
										children: [
											"不勾选的话，这 ",
											q,
											" 条只留在这里回看，不会发给模型。"
										]
									})
								] })
							]
						}),
						/* @__PURE__ */ I("details", {
							className: "st-block",
							children: [
								/* @__PURE__ */ I("summary", { children: ["接到哪 ", /* @__PURE__ */ I("small", { children: [
									s.title,
									" · ",
									ce(s)
								] })] }),
								/* @__PURE__ */ I("p", {
									className: "st-note",
									children: "要在别的小剧场或分支里接续，用右上角的切换。"
								}),
								/* @__PURE__ */ I("label", {
									className: "st-field",
									children: ["每次带多少条前文", /* @__PURE__ */ I("input", {
										type: "number",
										min: "0",
										max: "2000",
										disabled: m,
										value: u.context_messages ?? 12,
										onChange: (e) => K({ context_messages: Number(e.target.value) })
									})]
								}),
								/* @__PURE__ */ I("p", {
									className: "st-note",
									children: "正文按原样发送，不按字数截断。"
								})
							]
						}),
						/* @__PURE__ */ I("details", {
							className: "st-block",
							children: [
								/* @__PURE__ */ I("summary", { children: ["谁是谁 ", u.character ? /* @__PURE__ */ I("small", { children: Z(t.catalog, u.character, "角色卡") }) : /* @__PURE__ */ I("small", { children: "还没选角色卡" })] }),
								/* @__PURE__ */ I(Xt, {
									catalog: t.catalog,
									kinds: ["character"],
									label: "角色卡",
									value: u.character,
									onChange: ne
								}),
								/* @__PURE__ */ I("div", {
									className: "st-fields-two",
									children: [/* @__PURE__ */ I("label", {
										className: "st-field",
										children: ["你的名字", /* @__PURE__ */ I("input", {
											disabled: m,
											value: u.mapping.user_name || "",
											onChange: (e) => K({ mapping: {
												...u.mapping,
												user_name: e.target.value
											} })
										})]
									}), /* @__PURE__ */ I("label", {
										className: "st-field",
										children: ["角色名字", /* @__PURE__ */ I("input", {
											disabled: m,
											value: u.mapping.character_name || "",
											onChange: (e) => K({ mapping: {
												...u.mapping,
												character_name: e.target.value
											} })
										})]
									})]
								}),
								/* @__PURE__ */ I("label", {
									className: "st-field",
									children: ["你的设定（persona）", /* @__PURE__ */ I("textarea", {
										rows: "3",
										disabled: m,
										value: u.mapping.persona || "",
										onChange: (e) => K({ mapping: {
											...u.mapping,
											persona: e.target.value
										} })
									})]
								}),
								!u.mapping.persona && /* @__PURE__ */ I("p", {
									className: "st-note",
									children: "你的设定留空时发送会留空；角色名字或你的名字留空且已选角色卡/聊天记录时，保存后会自动沿用来源名。"
								}),
								/* @__PURE__ */ I("div", {
									className: "st-actions",
									children: [/* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										disabled: m || !u.mapping.user_name && !u.mapping.persona,
										onClick: () => n.saveUserProfile(u.mapping),
										children: "保存为我的资料"
									}), t.userProfile && /* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										disabled: m,
										onClick: () => K({ mapping: {
											...u.mapping,
											user_name: t.userProfile.user_name || u.mapping.user_name,
											persona: t.userProfile.persona || u.mapping.persona
										} }),
										children: "填入我的资料"
									})]
								}),
								/* @__PURE__ */ I("p", {
									className: "st-note",
									children: "若选定的角色卡自带内嵌世界书，会自动挂载到上方「世界书」列表，默认公开并开启非禁用条目。"
								})
							]
						}),
						/* @__PURE__ */ I("details", {
							className: "st-block",
							children: [
								/* @__PURE__ */ I("summary", { children: ["旧记忆 ", u.memory ? /* @__PURE__ */ I("small", { children: [u.memory.page_ids?.length || 0, " 页"] }) : /* @__PURE__ */ I("small", { children: "不用旧记忆" })] }),
								/* @__PURE__ */ I(Xt, {
									catalog: t.catalog,
									kinds: ["chat"],
									label: "含记忆扩展的聊天记录",
									value: u.memory,
									onChange: (e) => {
										K({ memory: e ? {
											...e,
											page_ids: []
										} : null }), re(e);
									}
								}),
								u.memory && /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("button", {
									type: "button",
									className: "text-button",
									onClick: () => re(u.memory),
									children: "读取记忆页"
								}), Q?.status === "ready" && ((Q.data?.memory_pages || []).length ? /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("div", {
									className: "st-actions",
									children: [/* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										disabled: m,
										onClick: () => K({ memory: {
											...u.memory,
											page_ids: (Q.data.memory_pages || []).map((e) => e.page_id)
										} }),
										children: [
											"全选 ",
											Q.data.memory_pages.length,
											" 页"
										]
									}), /* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										disabled: m,
										onClick: () => K({ memory: {
											...u.memory,
											page_ids: []
										} }),
										children: "全不选"
									})]
								}), /* @__PURE__ */ I("div", {
									className: "st-memory-pages",
									children: Q.data.memory_pages.map((e) => /* @__PURE__ */ I("div", {
										className: "st-memory-page",
										children: [/* @__PURE__ */ I("label", {
											className: "st-check",
											children: [/* @__PURE__ */ I("input", {
												type: "checkbox",
												disabled: m,
												checked: (u.memory.page_ids || []).includes(e.page_id),
												onChange: () => {
													let t = u.memory.page_ids || [];
													K({ memory: {
														...u.memory,
														page_ids: t.includes(e.page_id) ? t.filter((t) => t !== e.page_id) : [...t, e.page_id]
													} });
												}
											}), /* @__PURE__ */ I("span", { children: [e.title || e.page_id, /* @__PURE__ */ I("small", { children: [
												e.date || "日期未提供",
												" · ",
												e.character_count || 0,
												" 字"
											] })] })]
										}), /* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button",
											onClick: () => n.readOriginal(u.memory.source_id, u.memory.version, null, e.page_id),
											children: "看原页"
										})]
									}, e.page_id))
								})] }) : /* @__PURE__ */ I("p", {
									className: "st-note",
									children: "这份聊天没有可选的旧记忆页。"
								}))] }),
								/* @__PURE__ */ I("p", {
									className: "st-note",
									children: "只读取选中页的文字和日期；不会启用嵌入或自动提取。"
								})
							]
						}),
						/* @__PURE__ */ I("details", {
							className: "st-block",
							children: [
								/* @__PURE__ */ I("summary", { children: ["确认 ", /* @__PURE__ */ I("small", { children: Ae || "可以接续" })] }),
								/* @__PURE__ */ I("label", {
									className: "st-check",
									children: [/* @__PURE__ */ I("input", {
										type: "checkbox",
										checked: t.view?.speech_script === !0,
										onChange: (e) => n.setSpeechScript(e.target.checked)
									}), /* @__PURE__ */ I("span", { children: "让 AI 顺带写朗读稿（标好谁在说，台词用英文）" })]
								}),
								/* @__PURE__ */ I("p", {
									className: "st-note",
									children: "打开后，每次续写的回复里会多交一段人物台词朗读稿：每句标上说话人（你的名字和角色名）和语气标签（如 [amused]、[soft][sighs]），台词用英文。朗读时对白用那个人的声音，旁白仍由翻译模型现翻、用旁白声音。模型没交稿、漏标签或格式不对时，会自动退回翻译；旧消息没有稿子，也走翻译并按对白补语气。"
								}),
								/* @__PURE__ */ I("dl", {
									className: "st-facts",
									children: [
										/* @__PURE__ */ I("dt", { children: "聊天" }),
										/* @__PURE__ */ I("dd", { children: u.chat ? `第 ${u.chat.start_line || "?"}–${u.chat.end_line || "?"} 行${u.chat.include_hidden ? "（含隐藏）" : ""}` : "不接聊天" }),
										/* @__PURE__ */ I("dt", { children: "角色" }),
										/* @__PURE__ */ I("dd", { children: u.character ? Z(t.catalog, u.character, "角色卡") : "不换角色卡" }),
										/* @__PURE__ */ I("dt", { children: "世界书" }),
										/* @__PURE__ */ I("dd", { children: [
											(u.books || []).length,
											" 份 · ",
											pe,
											" 条"
										] }),
										/* @__PURE__ */ I("dt", { children: "旧记忆" }),
										/* @__PURE__ */ I("dd", { children: [u.memory?.page_ids?.length || 0, " 页"] }),
										/* @__PURE__ */ I("dt", { children: "前文" }),
										/* @__PURE__ */ I("dd", { children: [u.context_messages ?? 12, " 条"] })
									]
								})
							]
						})
					]
				})]
			}),
			/* @__PURE__ */ I("div", {
				ref: U,
				className: "st-apply-preview-anchor",
				children: /* @__PURE__ */ I(Qt, {
					state: t,
					controller: n,
					blocked: i || f,
					title: "这次会带过去的内容"
				})
			}),
			/* @__PURE__ */ I("div", {
				className: `st-apply-bar${ge.isDirty ? " is-dirty" : ""}`,
				children: [/* @__PURE__ */ I("span", {
					className: "st-apply-reason",
					children: f ? ge.isFirstAdopt ? "正在接续…" : "正在保存…" : Ae || (ge.isDirty ? /* @__PURE__ */ I("span", {
						className: "st-apply-diff",
						children: ge.summaryText
					}) : ge.summaryText)
				}), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [
						ge.isDirty && !ge.isFirstAdopt && /* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							disabled: m,
							onClick: Be,
							children: "还原"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							disabled: m || !we.length || ke || Oe,
							onClick: ze,
							children: "先看看会带什么"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "button primary",
							disabled: nt,
							onClick: Re,
							children: ge.isFirstAdopt ? "接续这些材料" : "保存改动"
						})
					]
				})]
			}),
			h !== null && (() => {
				let e = (u.books || [])[h];
				if (!e) return null;
				let n = fe(e), r = Number(n?.data?.max_record_characters) || W, i = (n?.data?.records || []).filter((e) => e.record_type === "worldbook_entry");
				return /* @__PURE__ */ I(Jn, {
					mode: "worldbook",
					title: "世界书条目调整",
					subtitle: `${Z(t.catalog, e, "世界书")} · ${i.length} 条`,
					records: i,
					selected: e.record_ids || [],
					overrides: e.entry_overrides || {},
					maxRecordCharacters: r,
					blockedIds: i.filter((e) => (e.character_count || 0) > r).map((e) => e.record_id),
					itemId: (e) => e.record_id,
					onClose: () => g(null),
					onApply: ({ selected: e, overrides: t }) => {
						K({ books: u.books.map((n, r) => r === h ? {
							...n,
							record_ids: e,
							entry_overrides: t
						} : n) }), g(null);
					}
				});
			})()
		]
	});
}
//#endregion
//#region src/sillytavern/PresetEditor.jsx
var lr = (e) => ({
	system: "系统材料",
	user: "用户材料",
	assistant: "演员材料"
})[e] || e || "未指定", ur = (e, t) => ({
	identifier: e.identifier || e.record_id,
	name: e.name || e.comment || e.identifier || e.record_id,
	content: e.text ?? e.content ?? "",
	role: e.role || "system",
	marker: e.marker === !0,
	is_divider: e.is_divider === !0,
	section_id: e.section_id || "core",
	section_title: e.section_title || "基础与系统槽位",
	section_exclusive: e.section_exclusive === !0,
	position: +(e.position === 1 || e.position === "absolute"),
	depth: Number.isInteger(e.depth) ? e.depth : 4,
	order: Number.isFinite(e.order) ? e.order : 100,
	enabled: e.is_divider === !0 ? !1 : t ? t.has(e.identifier || e.record_id) : e.enabled !== !1
}), dr = () => ({
	identifier: `custom-${crypto.randomUUID()}`,
	name: "新条目",
	content: "",
	role: "system",
	marker: !1,
	is_divider: !1,
	section_id: "core",
	section_title: "基础与系统槽位",
	section_exclusive: !1,
	position: 0,
	depth: 4,
	order: 100,
	enabled: !0,
	isNew: !0
});
function fr({ records: e = [], selected: t = [], source: n, onClose: r, onSave: i, onSaveAndApply: a, onApplySelection: o }) {
	let [s, c] = M(() => {
		let n = new Set(t || []);
		return e.map((e) => ur(e, n));
	}), [l, u] = M(""), [d, f] = M(() => /* @__PURE__ */ new Set()), [p, m] = M(!1), [h, g] = M(""), _ = j(r), v = j(null);
	_.current = r;
	let y = O(() => {
		let e = l.trim().toLowerCase();
		return s.map((e, t) => ({
			entry: e,
			index: t
		})).filter(({ entry: t }) => !e || `${t.name} ${t.identifier} ${t.section_title || ""} ${t.content}`.toLowerCase().includes(e));
	}, [s, l]);
	S(() => {
		let e = (e) => {
			e.key === "Escape" && !p && _.current?.();
		};
		window.addEventListener("keydown", e);
		let t = document.body.style.overflow;
		document.body.style.overflow = "hidden";
		let n = setTimeout(() => v.current?.focus(), 40);
		return () => {
			window.removeEventListener("keydown", e), document.body.style.overflow = t, clearTimeout(n);
		};
	}, [p]);
	let b = (e, t, n) => c((r) => {
		let i = r[e];
		return t === "enabled" && n === !0 && i?.section_exclusive && i.section_id ? r.map((t, n) => n === e ? {
			...t,
			enabled: !0
		} : !t.is_divider && t.section_id === i.section_id ? {
			...t,
			enabled: !1
		} : t) : r.map((r, i) => i === e ? {
			...r,
			[t]: n
		} : r);
	}), x = (e, t) => c((n) => {
		let r = e + t;
		if (r < 0 || r >= n.length) return n;
		let i = [...n];
		return [i[e], i[r]] = [i[r], i[e]], i;
	}), C = (e) => f((t) => {
		let n = new Set(t);
		return n.has(e) ? n.delete(e) : n.add(e), n;
	}), w = () => {
		let e = dr();
		u(""), c((t) => [...t, e]), f((t) => new Set(t).add(e.identifier));
	}, T = (e) => c((t) => t[e]?.marker || t[e]?.is_divider ? t : t.filter((t, n) => n !== e)), E = () => s.map((e) => e.marker ? {
		...e,
		content: void 0
	} : e), D = async (e = !1) => {
		if (!p) {
			m(!0), g("");
			try {
				let t = E();
				await (e && a ? a : i)(t) ? _.current?.() : g("这次没有保存成功；上方会显示原因，编辑内容还在这里。");
			} catch (e) {
				g(e?.message || "保存失败。");
			} finally {
				m(!1);
			}
		}
	}, k = s.filter((e) => !e.is_divider).length, A = s.filter((e) => !e.is_divider && e.enabled).length;
	return typeof document > "u" ? null : Sn(/* @__PURE__ */ I("div", {
		className: "st-wb-overlay",
		onMouseDown: (e) => {
			e.target === e.currentTarget && !p && _.current?.();
		},
		children: /* @__PURE__ */ I("section", {
			className: "st-wb st-pe",
			role: "dialog",
			"aria-modal": "true",
			"aria-label": "预设条目勾选与编辑",
			children: [
				/* @__PURE__ */ I("header", {
					className: "st-wb-head",
					children: [/* @__PURE__ */ I("div", { children: [/* @__PURE__ */ I("h2", { children: "预设条目（勾选 / 编辑）" }), /* @__PURE__ */ I("p", { children: [
						n?.filename || "预设",
						" · 当前 v",
						n?.version ?? "?",
						" · 默认单行折叠，点击条目可展开修改正文与位置"
					] })] }), /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button st-wb-close",
						disabled: p,
						onClick: _.current,
						children: "关闭"
					})]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-wb-tools",
					children: [
						/* @__PURE__ */ I("label", {
							className: "st-wb-search",
							children: /* @__PURE__ */ I("input", {
								ref: v,
								"aria-label": "搜索预设条目",
								value: l,
								onChange: (e) => u(e.target.value),
								placeholder: "搜索分组、条目名或正文…"
							})
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "button small",
							disabled: p,
							onClick: w,
							children: "新增条目"
						}),
						/* @__PURE__ */ I("span", {
							className: "st-wb-count",
							children: [
								"共 ",
								k,
								" 条 · 已启用 ",
								A,
								" 条"
							]
						})
					]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-wb-table-wrap st-pe-scroll",
					children: [y.map(({ entry: e, index: t }) => {
						if (e.is_divider) return /* @__PURE__ */ I("div", {
							className: "st-pe-divider",
							children: [
								/* @__PURE__ */ I("span", {
									className: "st-pe-index",
									children: t + 1
								}),
								/* @__PURE__ */ I("span", {
									className: "st-pe-move",
									children: [/* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										disabled: p || t === 0,
										onClick: () => x(t, -1),
										"aria-label": "上移",
										children: "↑"
									}), /* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										disabled: p || t === s.length - 1,
										onClick: () => x(t, 1),
										"aria-label": "下移",
										children: "↓"
									})]
								}),
								/* @__PURE__ */ I("strong", { children: ["分组：", e.section_title || e.name] }),
								e.section_exclusive && /* @__PURE__ */ I("small", { children: "互斥单选" })
							]
						}, e.identifier || t);
						let n = d.has(e.identifier);
						return /* @__PURE__ */ I("article", {
							className: `st-pe-entry${e.marker ? " is-marker" : ""}${n ? " is-expanded" : ""}`,
							children: [/* @__PURE__ */ I("div", {
								className: "st-pe-compact-row",
								children: [
									/* @__PURE__ */ I("span", {
										className: "st-pe-index",
										children: t + 1
									}),
									/* @__PURE__ */ I("span", {
										className: "st-pe-move",
										children: [/* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button",
											disabled: p || t === 0,
											onClick: () => x(t, -1),
											"aria-label": "上移",
											children: "↑"
										}), /* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button",
											disabled: p || t === s.length - 1,
											onClick: () => x(t, 1),
											"aria-label": "下移",
											children: "↓"
										})]
									}),
									/* @__PURE__ */ I("label", {
										className: "st-pe-check",
										children: [/* @__PURE__ */ I("input", {
											type: "checkbox",
											checked: e.enabled,
											disabled: p,
											onChange: (e) => b(t, "enabled", e.target.checked)
										}), " 启用"]
									}),
									/* @__PURE__ */ I("button", {
										type: "button",
										className: "st-pe-title-btn",
										"aria-expanded": n,
										onClick: () => C(e.identifier),
										children: [/* @__PURE__ */ I("strong", { children: e.name }), /* @__PURE__ */ I("small", { children: [
											e.section_title ? `${e.section_title} · ` : "",
											lr(e.role),
											" · 顺序 ",
											e.order,
											e.marker ? " · 系统标记" : ""
										] })]
									}),
									/* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button st-pe-expand-btn",
										"aria-expanded": n,
										onClick: () => C(e.identifier),
										children: n ? "收起" : "展开正文"
									})
								]
							}), n && /* @__PURE__ */ I("div", {
								className: "st-pe-detail",
								children: [/* @__PURE__ */ I("div", {
									className: "st-pe-line",
									children: [
										/* @__PURE__ */ I("label", {
											className: "st-pe-name",
											children: ["名称", /* @__PURE__ */ I("input", {
												value: e.name,
												disabled: p || e.marker,
												onChange: (e) => b(t, "name", e.target.value)
											})]
										}),
										/* @__PURE__ */ I("label", {
											className: "st-pe-role",
											children: ["角色", /* @__PURE__ */ I("select", {
												value: e.role,
												disabled: p || e.marker,
												onChange: (e) => b(t, "role", e.target.value),
												children: [
													/* @__PURE__ */ I("option", {
														value: "system",
														children: "系统材料"
													}),
													/* @__PURE__ */ I("option", {
														value: "user",
														children: "用户材料"
													}),
													/* @__PURE__ */ I("option", {
														value: "assistant",
														children: "演员材料"
													})
												]
											})]
										}),
										/* @__PURE__ */ I("label", {
											className: "st-pe-pos",
											children: ["位置", /* @__PURE__ */ I("select", {
												value: e.position,
												disabled: p || e.marker,
												onChange: (e) => b(t, "position", Number(e.target.value)),
												children: [/* @__PURE__ */ I("option", {
													value: 0,
													children: "相对"
												}), /* @__PURE__ */ I("option", {
													value: 1,
													children: "绝对深度"
												})]
											})]
										}),
										/* @__PURE__ */ I("label", {
											className: "st-pe-num",
											children: ["深度", /* @__PURE__ */ I("input", {
												type: "number",
												min: "0",
												step: "1",
												value: e.depth,
												disabled: p || e.marker,
												onChange: (e) => b(t, "depth", e.target.value === "" ? 0 : Number(e.target.value))
											})]
										}),
										/* @__PURE__ */ I("label", {
											className: "st-pe-num",
											children: ["顺序", /* @__PURE__ */ I("input", {
												type: "number",
												step: "1",
												value: e.order,
												disabled: p || e.marker,
												onChange: (e) => b(t, "order", e.target.value === "" ? 0 : Number(e.target.value))
											})]
										}),
										/* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button danger st-pe-delete",
											disabled: p || e.marker,
											title: e.marker ? "系统标记不能删除" : "删除这条",
											onClick: () => T(t),
											children: "删除"
										})
									]
								}), e.marker ? /* @__PURE__ */ I("p", {
									className: "st-pe-marker",
									children: [
										"系统标记 · ",
										lr(e.role),
										" · 正文不可改、不可删除"
									]
								}) : /* @__PURE__ */ I("label", {
									className: "st-pe-content",
									children: ["正文", /* @__PURE__ */ I("textarea", {
										rows: "4",
										value: e.content,
										disabled: p,
										onChange: (e) => b(t, "content", e.target.value),
										placeholder: e.isNew ? "新条目的正文" : "条目正文"
									})]
								})]
							})]
						}, e.identifier);
					}), !y.length && /* @__PURE__ */ I("p", {
						className: "st-note st-wb-empty",
						children: "没有匹配的条目。"
					})]
				}),
				h && /* @__PURE__ */ I("p", {
					className: "st-error-text",
					role: "alert",
					children: h
				}),
				/* @__PURE__ */ I("footer", {
					className: "st-wb-foot",
					children: [/* @__PURE__ */ I("div", {
						className: "st-actions",
						children: /* @__PURE__ */ I("span", {
							className: "st-wb-muted",
							children: "点「保存新版并立即应用」会生成新版本并立刻同步到当前剧场。"
						})
					}), /* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button",
								disabled: p,
								onClick: _.current,
								children: "取消"
							}),
							o && /* @__PURE__ */ I("button", {
								type: "button",
								className: "button",
								disabled: p,
								onClick: () => o(s.filter((e) => !e.is_divider && e.enabled).map((e) => e.identifier)),
								children: "只保存勾选"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button",
								disabled: p,
								onClick: () => void D(!1),
								children: p ? "正在保存…" : "另存新版本"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button primary",
								disabled: p,
								onClick: () => void D(!0),
								children: p ? "正在保存并应用…" : "保存新版并立即应用"
							})
						]
					})]
				})
			]
		})
	}), document.body);
}
//#endregion
//#region src/sillytavern/ArrangementPage.jsx
var pr = "【本分支硬规则 · 高于角色卡/世界书/预设/旧文】\n1. 当前模式：灵体（未显化）。Leon 没有实体，不能移动/拿起/扫落任何现实物体，不能实际抱起或搬运 Ada。\n2. 所有接触都是幻触：可以有温度、压力、重量感、呼吸感、拥抱/被环住的感觉，但现实物体和 Ada 的身体不被实际位移。若本场明确写“显化”，才允许实体接触；显化时体温偏热。\n3. 幻触的温度是温热的，接近或高于正常体温；禁止冷/凉/冰/尸体般的手、唇、皮肤、胸口。预设里的“温差”按“他比她热”执行；cold/cool 只形容态度，不形容体温。\n4. Ada 是凡人，不是吸血鬼新娘/衍体；BG3 转化线是另一条时间线，不适用于本分支。\n5. 本体论细节可以模糊；但物理边界、体温、身份这三条不可模糊。预设里的“器物交互”在本分支只用于声音/感知/能量/语言，不移动实物；“写影不写形”不改变物理边界。旧文/记忆/预设若冲突，以本条为准。\n6. 年龄与认知边界：Leon 的真实年龄比万年更老，具体数字是黑箱；目前阶段他并没有告知 Ada，所以 Ada 的认知里他是理所应当的“二百来岁”——这是 Ada 的有限认知，不是叙述者事实。游戏写的 200 余岁只是 Larian/BG3 版本，不是他的完整年龄。不要写“for two hundred years…”作为他的总年龄、全部创伤、全部等待或全部经验；“两百年”只能在明确限定为 Cazador 手下那段衍体时期时使用，默认少用/不用。不要改写成“正好一万岁/十万岁”这种精确数字。年龄被问到时，他不主动交出真实数字，Ada 可以继续以为他二百来岁；叙述者不要替 Ada 确认这个数字。", mr = {
	system: "系统",
	user: "用户",
	assistant: "演员"
};
function hr(e) {
	let t = [];
	for (let n of String(e || "").split(/\r?\n/)) {
		let e = n.trim();
		if (!e) continue;
		let r = e.match(/^([^=\t]+?)(?:\s*(?:=|->|\t)\s*(.*))?$/);
		if (!r) continue;
		let i = r[1].trim(), a = (r[2] ?? "").trim();
		i && t.push({
			source: i,
			target: a
		});
	}
	return t;
}
function gr({ state: e, controller: t, params: n, onOpenSettings: r }) {
	let i = e.view?.scope?.theater_id || null, a = !!i, o = e.translationMode === "bilingual" || e.translationMode === "zh_only" ? e.translationMode : "off", [s, c] = M(() => !!n?.openGlossary), [l, u] = M(() => a ? "theater" : "global"), [d, f] = M(""), [p, m] = M(!1), [h, g] = M(""), [_, v] = M("");
	S(() => {
		n?.openGlossary && c(!0);
	}, [n?.openGlossary]), S(() => {
		!a && l === "theater" && u("global");
	}, [a, l]), S(() => {
		(s || e.translationStatus) && t.loadTranslationStatus?.(i);
	}, [s, i]);
	let y = l === "theater" && a ? e.translationStatus?.theater_glossary || [] : e.translationStatus?.global_glossary || [], b = JSON.stringify([l, i || ""]), x = JSON.stringify([
		l,
		i || "",
		y
	]), [C, w] = M(() => y.map((e) => ({
		source: e.source || "",
		target: e.target || ""
	}))), [T, E] = M(!1), D = j(x), O = j(b);
	S(() => {
		(O.current !== b || D.current !== x && !T) && (O.current = b, D.current = x, w(y.map((e) => ({
			source: e.source || "",
			target: e.target || ""
		}))), E(!1));
	}, [
		b,
		x,
		T
	]);
	let k = (e.translationStatus?.theater_glossary || []).length, A = (e.translationStatus?.global_glossary || []).length, N = o === "bilingual" ? "逐段对照" : o === "zh_only" ? "仅看译文" : "已关闭", P = e.translationStatus, F = P ? `${P.configured ? "密钥已就绪" : "未配置密钥"} · 本月已用 ${Number(P.used_chars || 0).toLocaleString("en-US")}${(Number.isInteger(P.monthly_char_limit) ? P.monthly_char_limit : 45e4) > 0 ? ` / ${(Number.isInteger(P.monthly_char_limit) ? P.monthly_char_limit : 45e4).toLocaleString("en-US")}` : "（不限）"} 字符` : "展开后自动读取本月额度与词表", L = (e, t, n) => {
		E(!0), g(""), v(""), w((r) => r.map((r, i) => i === e ? {
			...r,
			[t]: n
		} : r));
	}, R = (e) => {
		E(!0), g(""), v(""), w((t) => t.filter((t, n) => n !== e));
	};
	return /* @__PURE__ */ I("details", {
		className: "st-block st-glossary-panel",
		open: s,
		onToggle: (e) => {
			e?.currentTarget && c(!!e.currentTarget.open);
		},
		children: [/* @__PURE__ */ I("summary", { children: [/* @__PURE__ */ I("span", { children: "中英对照与专有名词表" }), /* @__PURE__ */ I("small", { children: [
			N,
			" · ",
			a ? `本剧场 ${k} / 全局 ${A} 条` : `全局 ${A} 条`
		] })] }), /* @__PURE__ */ I("div", {
			className: "st-glossary-body",
			children: [
				/* @__PURE__ */ I("div", {
					className: "st-glossary-bar",
					children: [/* @__PURE__ */ I("div", {
						className: "st-segmented",
						role: "group",
						"aria-label": "中英对照模式",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								"aria-pressed": o === "off",
								onClick: () => t.setTranslationMode?.("off"),
								children: "关闭"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								"aria-pressed": o === "bilingual",
								onClick: () => t.setTranslationMode?.("bilingual"),
								children: "逐段对照"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								"aria-pressed": o === "zh_only",
								onClick: () => t.setTranslationMode?.("zh_only"),
								children: "仅看译文"
							})
						]
					}), r && /* @__PURE__ */ I("button", {
						type: "button",
						className: "button small",
						onClick: () => r("translation"),
						children: "配置翻译 Key"
					})]
				}),
				/* @__PURE__ */ I("p", {
					className: "st-glossary-quota",
					children: F
				}),
				/* @__PURE__ */ I("div", {
					className: "st-glossary-scopes",
					role: "group",
					"aria-label": "专有名词作用域",
					children: [/* @__PURE__ */ I("button", {
						type: "button",
						className: "st-wb-filter-pill",
						"aria-pressed": l === "theater",
						disabled: !a,
						onClick: () => {
							u("theater"), g(""), v("");
						},
						children: ["本剧场专属", a ? `（${k}）` : "（未打开剧场）"]
					}), /* @__PURE__ */ I("button", {
						type: "button",
						className: "st-wb-filter-pill",
						"aria-pressed": l === "global",
						onClick: () => {
							u("global"), g(""), v("");
						},
						children: [
							"全局通用（",
							A,
							"）"
						]
					})]
				}),
				/* @__PURE__ */ I("p", {
					className: "st-note",
					children: "指定专有名词固定译法；右侧译名留空则翻译时保留原英文不译（本剧场词条优先于全局词条）。"
				}),
				/* @__PURE__ */ I("div", {
					className: "st-glossary-rows",
					children: [C.map((e, t) => /* @__PURE__ */ I("div", {
						className: "st-fields-two st-glossary-row",
						children: [/* @__PURE__ */ I("label", {
							className: "st-field",
							children: [/* @__PURE__ */ I("span", { children: "原词" }), /* @__PURE__ */ I("input", {
								"aria-label": `英文原词 ${t + 1}`,
								value: e.source,
								placeholder: "英文原词，如 Waterdeep",
								onChange: (e) => L(t, "source", e.target.value)
							})]
						}), /* @__PURE__ */ I("div", {
							className: "st-glossary-target-cell",
							children: [/* @__PURE__ */ I("label", {
								className: "st-field",
								children: [/* @__PURE__ */ I("span", { children: "指定译名（留空保留原英文）" }), /* @__PURE__ */ I("input", {
									"aria-label": `指定译名 ${t + 1}`,
									value: e.target,
									placeholder: "指定译名（留空则保留原英文），如 深水城",
									onChange: (e) => L(t, "target", e.target.value)
								})]
							}), /* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button danger st-glossary-remove",
								onClick: () => R(t),
								children: "删除"
							})]
						})]
					}, t)), !C.length && /* @__PURE__ */ I("p", {
						className: "st-note",
						children: "当前范围还没有词条，可点下方「+ 添加词条」或批量粘贴。"
					})]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [/* @__PURE__ */ I("button", {
						type: "button",
						className: "button small",
						onClick: () => {
							E(!0), g(""), v(""), w((e) => [...e, {
								source: "",
								target: ""
							}]);
						},
						children: "+ 添加词条"
					}), /* @__PURE__ */ I("button", {
						type: "button",
						className: "button small primary",
						disabled: p,
						onClick: async () => {
							if (!(p || typeof t.saveTranslationGlossary != "function")) {
								m(!0), g(""), v("");
								try {
									let e = C.map((e) => ({
										source: String(e.source || "").trim(),
										target: String(e.target || "").trim()
									})).filter((e) => e.source.length > 0);
									await t.saveTranslationGlossary(l, e, i), w(e), E(!1), g(`词表已保存（共 ${e.length} 条）${o === "off" ? "。" : "，当前页译文已触发更新。"}`);
								} catch (e) {
									v(e?.message || "词表保存未成功，请稍后重试。");
								} finally {
									m(!1);
								}
							}
						},
						children: p ? "正在保存…" : "保存词表"
					})]
				}),
				_ && /* @__PURE__ */ I("p", {
					className: "st-error-text",
					role: "alert",
					children: _
				}),
				h && /* @__PURE__ */ I("p", {
					className: "st-note",
					role: "status",
					children: h
				}),
				/* @__PURE__ */ I("details", {
					className: "st-glossary-batch",
					children: [/* @__PURE__ */ I("summary", { children: "批量粘贴（每行：原词 = 译名）" }), /* @__PURE__ */ I("div", {
						className: "st-glossary-batch-body",
						children: [/* @__PURE__ */ I("label", {
							className: "st-field",
							children: [/* @__PURE__ */ I("span", { children: "每行一条；留空等号右侧表示保留原英文" }), /* @__PURE__ */ I("textarea", {
								rows: "4",
								"aria-label": "批量粘贴专有名词",
								value: d,
								placeholder: "Waterdeep = 深水城\nCandlekeep = 烛堡\nObserver_One =",
								onChange: (e) => f(e.target.value)
							})]
						}), /* @__PURE__ */ I("div", {
							className: "st-actions",
							children: /* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								disabled: !d.trim(),
								onClick: () => {
									let e = hr(d);
									e.length && (E(!0), v(""), w((t) => {
										let n = [...t];
										for (let t of e) {
											let e = t.source.toLowerCase(), r = n.findIndex((t) => (t.source || "").trim().toLowerCase() === e);
											r >= 0 ? n[r] = {
												source: t.source,
												target: t.target
											} : n.push({
												source: t.source,
												target: t.target
											});
										}
										return n;
									}), f(""), g(`已解析追加 ${e.length} 条词条，点击「保存词表」即可生效。`));
								},
								children: "解析并填入词表"
							})
						})]
					})]
				})
			]
		})]
	});
}
function _r({ state: e, controller: t, blocked: n, params: i, onOpenSettings: a }) {
	let o = e.view?.arrangement, [s, c] = M(() => ({
		mode: "preset",
		preset: null,
		enabled_prompt_ids: [],
		private_prompt_ids: [],
		package_ids: [],
		direction: "",
		hard_rules: "",
		...o
	})), [l, u] = M(!1), [d, f] = M(!1), [p, m] = M(""), [h, g] = M({}), [_, v] = M({}), y = j(null);
	S(() => {
		c({
			mode: "preset",
			preset: null,
			enabled_prompt_ids: [],
			private_prompt_ids: [],
			package_ids: [],
			direction: "",
			hard_rules: "",
			...o
		});
	}, [JSON.stringify([
		e.view?.scope?.theater_id,
		e.view?.scope?.branch_id,
		o
	])]);
	let b = (e) => {
		t.clearApplyPreview(), c((t) => ({
			...t,
			...e
		}));
	}, x = s.preset ? e.directories[J(s.preset)] : null, C = (x?.data?.records || []).filter((e) => e.record_type === "preset_prompt"), w = C.filter(ue).map((e) => e.identifier).filter(Boolean), T = O(() => fe(C), [C]), E = p.trim().toLowerCase(), D = O(() => E ? T.map((e) => ({
		...e,
		matchedItems: e.items.filter((t) => `${t.name || ""} ${t.identifier || ""} ${t.text || ""}`.toLowerCase().includes(E) || e.title.toLowerCase().includes(E))
	})).filter((e) => e.matchedItems.length > 0) : T.map((e) => ({
		...e,
		matchedItems: e.items
	})), [T, E]);
	S(() => {
		s.preset && (e.directories[J(s.preset)] || t.loadDirectory(s.preset.source_id, s.preset.version));
	}, [s.preset?.source_id, s.preset?.version]);
	let k = j("");
	if (S(() => {
		if (!s.preset || x?.status !== "ready") return;
		let t = J(s.preset);
		if (k.current === t || (k.current = t, (s.enabled_prompt_ids || []).length)) return;
		let n = e.catalog?.sources?.find((e) => e.source_id === s.preset.source_id)?.defaults || {}, r = new Set(C.filter((e) => e.is_divider !== !0).map((e) => e.identifier || e.record_id)), i = Array.isArray(n.enabled_prompt_ids) ? n.enabled_prompt_ids.filter((e) => r.has(e)) : [], a = i.length ? i : de(C), o = {};
		a.length && (o.enabled_prompt_ids = a, o.private_prompt_ids = w), !s.direction && n.direction && (o.direction = n.direction), !s.hard_rules && n.hard_rules && (o.hard_rules = n.hard_rules), Object.keys(o).length && b(o);
	}, [
		x?.status,
		s.preset?.source_id,
		s.preset?.version
	]), S(() => {
		let e = i?.presetEditor || i?.workbench;
		e && y.current !== e && s.preset && x?.status === "ready" && C.length && (y.current = e, f(!0));
	}, [
		i?.presetEditor,
		i?.workbench,
		x?.status,
		C.length,
		s.preset?.source_id,
		s.preset?.version
	]), !e.view) return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [/* @__PURE__ */ I(gr, {
			state: e,
			controller: t,
			params: i,
			onOpenSettings: a
		}), /* @__PURE__ */ I("p", {
			className: "st-note",
			children: "还没有打开小剧场。"
		})]
	});
	let A = {
		...s,
		preset: s.mode === "preset" ? s.preset : null,
		private_prompt_ids: s.mode === "preset" ? C.length ? w : s.private_prompt_ids : [],
		enabled_prompt_ids: s.mode === "preset" && s.enabled_prompt_ids || [],
		package_ids: s.mode === "literary" ? s.package_ids : []
	}, N = s.mode === "literary" || !!s.preset, P = Z(e.catalog, s.preset, "已选预设"), F = Z(e.catalog, o?.preset, "当前预设"), L = s.mode === "preset" && s.preset && (!o?.preset || J(s.preset) !== J(o.preset)), R = e.applyPreview?.director_request_id ? e.applyPreview : null, z = new Set(s.enabled_prompt_ids || []);
	return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [
			/* @__PURE__ */ I(gr, {
				state: e,
				controller: t,
				params: i,
				onOpenSettings: a
			}),
			R && /* @__PURE__ */ I("div", {
				className: "st-director-preview-banner",
				role: "status",
				children: [/* @__PURE__ */ I("div", { children: [/* @__PURE__ */ I("strong", { children: "正在检查导演建议的完整预览" }), /* @__PURE__ */ I("p", {
					className: "st-note",
					children: "预览不会改动当前剧场已生效的设置；你可以直接应用这份建议，或查看下方详细差异。"
				})] }), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "button primary small",
							disabled: n || l,
							onClick: () => t.adoptDirectorCandidate(R.director_request_id, { persistDefaults: !1 }),
							children: "仅应用到本剧场"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "button small",
							disabled: n || l,
							onClick: () => t.adoptDirectorCandidate(R.director_request_id, { persistDefaults: !0 }),
							children: "应用并存为全局默认"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							onClick: () => t.clearApplyPreview(),
							children: "关闭预览"
						})
					]
				})]
			}),
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: [
					"现在生效：",
					Fe[o?.mode] || "还没设文风",
					o?.preset ? ` · ${F} · v${o.preset.version}` : "",
					"。换了之后只影响以后发出去的内容；已有正文和原文件不变。"
				]
			}),
			/* @__PURE__ */ I("div", {
				className: "st-segmented",
				role: "group",
				"aria-label": "文风来源",
				children: Object.entries(Fe).map(([e, t]) => /* @__PURE__ */ I("button", {
					type: "button",
					"aria-pressed": s.mode === e,
					onClick: () => b({ mode: e }),
					children: t
				}, e))
			}),
			s.mode === "preset" ? /* @__PURE__ */ I(r, { children: [
				/* @__PURE__ */ I(Xt, {
					catalog: e.catalog,
					kinds: ["preset"],
					label: "已保存的预设",
					value: s.preset,
					onChange: (e) => {
						b({
							preset: e,
							enabled_prompt_ids: [],
							private_prompt_ids: []
						}), e && t.loadDirectory(e.source_id, e.version);
					}
				}),
				s.preset && /* @__PURE__ */ I("button", {
					type: "button",
					className: "button small",
					onClick: () => t.loadDirectory(s.preset.source_id, s.preset.version, { force: !0 }),
					children: "读取条目"
				}),
				L && /* @__PURE__ */ I("p", {
					className: "st-warning",
					role: "status",
					children: [
						"已选「",
						P,
						" · v",
						s.preset.version,
						"」，但还没应用。点下面的「用这个文风」才生效。"
					]
				}),
				x?.status === "loading" && /* @__PURE__ */ I("p", {
					className: "st-note",
					role: "status",
					children: "正在读取…"
				}),
				C.length > 0 && /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("div", {
					className: "st-preset-toolbar",
					children: [/* @__PURE__ */ I("label", {
						className: "st-field st-preset-search",
						children: ["搜索预设条目", /* @__PURE__ */ I("input", {
							value: p,
							onChange: (e) => m(e.target.value),
							placeholder: "搜索分组、条目名或正文…"
						})]
					}), /* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								onClick: () => g(Object.fromEntries(T.map((e) => [e.id, !0]))),
								children: "全部展开"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								onClick: () => g(Object.fromEntries(T.map((e) => [e.id, !1]))),
								children: "全部收起"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								onClick: () => {
									let e = de(C);
									b({
										enabled_prompt_ids: e,
										private_prompt_ids: w
									});
								},
								children: "恢复原文件勾选"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								disabled: n,
								onClick: () => f(!0),
								children: "编辑条目 / 正文"
							})
						]
					})]
				}), /* @__PURE__ */ I("div", {
					className: "st-preset-sections",
					children: [D.map((e) => {
						let t = e.items.filter((e) => z.has(e.identifier || e.record_id)).length, n = _[e.id] === !0;
						return /* @__PURE__ */ I("details", {
							className: "st-preset-section",
							open: E ? !0 : !!h[e.id],
							onToggle: (t) => {
								if (E) return;
								let n = t.currentTarget.open;
								g((t) => t[e.id] === n ? t : {
									...t,
									[e.id]: n
								});
							},
							children: [/* @__PURE__ */ I("summary", {
								className: "st-preset-section-head",
								children: [/* @__PURE__ */ I("span", {
									className: "st-preset-section-title",
									children: [e.title, e.exclusive && !/选一|单选|互斥/.test(e.title) ? "（选一）" : ""]
								}), /* @__PURE__ */ I("small", {
									className: "st-preset-section-count",
									children: [
										"· 已选 ",
										t,
										"/",
										e.items.length
									]
								})]
							}), /* @__PURE__ */ I("div", {
								className: "st-preset-section-body",
								children: [e.exclusive && /* @__PURE__ */ I("label", {
									className: "st-check st-section-multi",
									children: [/* @__PURE__ */ I("input", {
										type: "checkbox",
										checked: n,
										onChange: (t) => v((n) => ({
											...n,
											[e.id]: t.target.checked
										}))
									}), /* @__PURE__ */ I("span", { children: "允许同组多选（默认互斥单选）" })]
								}), /* @__PURE__ */ I("ul", {
									className: "st-preset-item-list",
									children: e.matchedItems.map((e, t) => {
										let r = e.identifier || e.record_id, i = z.has(r);
										return /* @__PURE__ */ I("li", {
											className: `st-preset-item${i ? " is-selected" : ""}`,
											children: [/* @__PURE__ */ I("label", {
												className: "st-preset-item-row",
												children: [
													/* @__PURE__ */ I("input", {
														type: "checkbox",
														"aria-label": `选择 ${e.name || r}`,
														checked: i,
														onChange: () => b({ enabled_prompt_ids: pe(C, s.enabled_prompt_ids, r, { allowMulti: n }) })
													}),
													/* @__PURE__ */ I("span", {
														className: "st-preset-item-name",
														children: e.name || e.comment || r
													}),
													/* @__PURE__ */ I("small", {
														className: "st-preset-item-meta",
														children: [
															mr[e.role] || e.role || "",
															e.order == null ? "" : ` · 顺 ${e.order}`,
															ue(e) ? " · 私人" : ""
														]
													})
												]
											}), e.text && /* @__PURE__ */ I("details", {
												className: "st-preset-item-text",
												children: [/* @__PURE__ */ I("summary", { children: "看正文" }), /* @__PURE__ */ I("pre", { children: e.text })]
											})]
										}, r || t);
									})
								})]
							})]
						}, e.id);
					}), !D.length && /* @__PURE__ */ I("p", {
						className: "st-note",
						children: "没有匹配的预设条目。"
					})]
				})] })
			] }) : /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("p", {
				className: "st-note",
				children: "用完整的文风原文和选中的文风包，按原顺序；不会叠加酒馆预设或 DND 规则。"
			}), /* @__PURE__ */ I("div", {
				className: "st-style-packages",
				children: [(e.catalog?.style_packages || []).map((e) => /* @__PURE__ */ I("label", {
					className: "st-check",
					children: [/* @__PURE__ */ I("input", {
						type: "checkbox",
						checked: s.package_ids.includes(e.id),
						onChange: () => b({ package_ids: s.package_ids.includes(e.id) ? s.package_ids.filter((t) => t !== e.id) : [...s.package_ids, e.id] })
					}), /* @__PURE__ */ I("span", { children: [e.name, /* @__PURE__ */ I("small", { children: ["v", e.version] })] })]
				}, e.id)), !e.catalog?.style_packages?.length && /* @__PURE__ */ I("p", {
					className: "st-note",
					children: "文风库里还没有可用的包。"
				})]
			})] }),
			/* @__PURE__ */ I("label", {
				className: "st-field",
				children: ["这次想怎么写", /* @__PURE__ */ I("textarea", {
					rows: "3",
					value: s.direction || "",
					onChange: (e) => b({ direction: e.target.value }),
					placeholder: "选填：一句话说明氛围、节奏或视角。"
				})]
			}),
			/* @__PURE__ */ I("label", {
				className: "st-field",
				children: ["最后发送的硬规则", /* @__PURE__ */ I("textarea", {
					rows: "8",
					value: s.hard_rules || "",
					onChange: (e) => b({ hard_rules: e.target.value }),
					placeholder: "这段会拼在最终交接之后发送，优先级最高。写“必须/禁止”的短句，别写长篇设定。"
				})]
			}),
			/* @__PURE__ */ I("div", {
				className: "st-actions",
				children: /* @__PURE__ */ I("button", {
					type: "button",
					className: "button small",
					onClick: () => b({ hard_rules: pr }),
					children: "填入灵体/体温推荐规则"
				})
			}),
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: "硬规则会出现在这次请求的最后一条；如果它和世界书、记忆或预设冲突，以它为准。"
			}),
			/* @__PURE__ */ I(Qt, {
				state: e,
				controller: t,
				blocked: n || l,
				title: "换文风会变成这样"
			}),
			/* @__PURE__ */ I("div", {
				className: "st-apply-bar",
				children: [/* @__PURE__ */ I("span", {
					className: "st-apply-reason",
					children: l ? "正在应用…" : N ? "" : "先选一份预设或一个文风包"
				}), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [s.mode === "preset" && s.preset && /* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						disabled: n || l,
						onClick: () => t.saveSourceDefaults({
							source_id: s.preset.source_id,
							kind: "preset",
							defaults: {
								enabled_prompt_ids: s.enabled_prompt_ids || [],
								direction: s.direction || "",
								hard_rules: s.hard_rules || ""
							}
						}),
						children: "存为该预设默认"
					}), /* @__PURE__ */ I("button", {
						type: "button",
						className: "button primary",
						disabled: n || l || !N,
						onClick: async () => {
							if (N && !n) {
								u(!0);
								try {
									await t.adoptArrangement(A);
								} finally {
									u(!1);
								}
							}
						},
						children: "用这个文风"
					})]
				})]
			}),
			d && s.preset && /* @__PURE__ */ I(fr, {
				records: C,
				selected: s.enabled_prompt_ids || [],
				source: {
					...s.preset,
					filename: P
				},
				onClose: () => f(!1),
				onApplySelection: (e) => {
					b({ enabled_prompt_ids: e }), f(!1);
				},
				onSave: async (e) => {
					let n = await t.savePresetCopy({
						source_id: s.preset.source_id,
						base_version: s.preset.version,
						entries: e
					});
					if (!n) return null;
					let r = e.filter((e) => e.enabled && !e.is_divider).map((e) => e.identifier);
					return b({
						preset: n.source,
						enabled_prompt_ids: r,
						private_prompt_ids: []
					}), n;
				},
				onSaveAndApply: async (e) => {
					let n = await t.savePresetCopy({
						source_id: s.preset.source_id,
						base_version: s.preset.version,
						entries: e
					});
					if (!n) return null;
					let r = e.filter((e) => e.enabled && !e.is_divider).map((e) => e.identifier), i = {
						...A,
						mode: "preset",
						preset: n.source,
						enabled_prompt_ids: r,
						private_prompt_ids: []
					};
					return b({
						preset: n.source,
						enabled_prompt_ids: r,
						private_prompt_ids: []
					}), await t.adoptArrangement(i), n;
				}
			})
		]
	});
}
//#endregion
//#region src/sillytavern/DirectorPage.jsx
function vr(e) {
	if (typeof e == "number" && Number.isFinite(e)) return e;
	if (typeof e == "string" && e.trim()) {
		let t = Date.parse(e);
		if (Number.isFinite(t)) return t;
	}
	return null;
}
function yr(e) {
	return e ? typeof e == "string" ? e.trim() : typeof e == "object" ? String(e.label || e.model || e.provider_id || "").trim() : "" : "";
}
function br(e) {
	return e ? typeof e == "string" ? e.trim() : typeof e == "object" ? String(e.label || e.summary || e.name || "").trim() : "" : "";
}
function xr({ traces: e = [], defaultOpen: t = !1 }) {
	return !Array.isArray(e) || e.length === 0 ? null : /* @__PURE__ */ I("details", {
		className: "st-tool-traces",
		open: t || void 0,
		children: [/* @__PURE__ */ I("summary", { children: [
			"🔍 已查阅 ",
			e.length,
			" 项资料"
		] }), /* @__PURE__ */ I("ul", {
			className: "st-tool-trace-list",
			children: e.map((e, t) => {
				let n = typeof e == "string" ? e : String(e?.label || e?.name || "查阅资料"), r = typeof e == "object" && e?.summary ? String(e.summary) : "", i = typeof e == "object" && e?.status ? e.status : "done";
				return /* @__PURE__ */ I("li", {
					"data-status": i,
					children: [/* @__PURE__ */ I("span", {
						className: "st-tool-trace-label",
						children: [i === "error" ? "⚠ " : "", n]
					}), r && /* @__PURE__ */ I("small", {
						className: "st-tool-trace-summary",
						children: r
					})]
				}, e?.tool_id || t);
			})
		})]
	});
}
function Sr({ job: e, onCancel: t }) {
	let [n] = M(() => Date.now()), [r, i] = M(() => Date.now());
	if (S(() => {
		i(Date.now());
		let e = setInterval(() => i(Date.now()), 1e3);
		return () => clearInterval(e);
	}, [e?.request_id]), !e) return null;
	let a = vr(e.started_at || e.created_at) ?? e.localStartedAt ?? n, o = Math.max(0, Math.floor((r - a) / 1e3)), s = e.live_stream || {}, c = Number(s.char_count || 0) || 0, l = typeof s.preview_text == "string" ? s.preview_text : "", u = br(s.active_tool), d = Array.isArray(s.tool_traces) ? s.tool_traces : [];
	return /* @__PURE__ */ I("article", {
		className: "st-live-card is-director",
		role: "status",
		"aria-live": "polite",
		children: [
			/* @__PURE__ */ I("header", {
				className: "st-live-head",
				children: [/* @__PURE__ */ I("div", {
					className: "st-live-meta",
					children: [/* @__PURE__ */ I("strong", { children: "正在与导演讨论…" }), /* @__PURE__ */ I("span", { children: [
						"已耗时 ",
						o,
						" 秒 / 已生成 ",
						c,
						" 字"
					] })]
				}), t && /* @__PURE__ */ I("button", {
					type: "button",
					className: "button small danger",
					onClick: () => t(e.request_id),
					children: "停止生成"
				})]
			}),
			u && /* @__PURE__ */ I("div", {
				className: "st-tool-active-pill",
				role: "status",
				children: [/* @__PURE__ */ I("span", {
					className: "st-tool-dot",
					"aria-hidden": "true"
				}), /* @__PURE__ */ I("span", { children: u })]
			}),
			d.length > 0 && /* @__PURE__ */ I(xr, {
				traces: d,
				defaultOpen: !0
			}),
			l ? /* @__PURE__ */ I("div", {
				className: "st-live-preview st-director-prose",
				children: /* @__PURE__ */ I(Pt, { text: l })
			}) : /* @__PURE__ */ I("p", {
				className: "st-note",
				children: u ? "正在按需查阅资料并整理回复…" : "正在等待导演回应…"
			})
		]
	});
}
function Cr({ state: e, controller: t, blocked: n, go: r }) {
	if (!e.view) return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: /* @__PURE__ */ I("p", {
			className: "st-note",
			children: "还没有打开小剧场。"
		})
	});
	let i = e.view.director_messages || [], a = e.attempt || (U(e.view?.active_job) ? e.view.active_job : null), o = !!(a && a.operation === "discuss"), s = e.lastFailedJob && e.lastFailedJob.operation === "discuss" ? e.lastFailedJob : null, c = e.catalog?.director_models || null, l = c?.default || null, u = Array.isArray(c?.options) ? c.options : [], d = e.directorModelOverride || null, f = d?.provider_id ? u.find((e) => e.provider_id === d.provider_id && (e.model || null) === (d.model || null)) : null, p = f ? f.option_id : d?.provider_id ? `${d.provider_id}::${d.model || ""}` : "default", m = l?.label ? `默认：${l.label}` : "默认导演模型";
	return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [
			/* @__PURE__ */ I("section", {
				className: "st-director-toolbar",
				"aria-label": "小剧场导演模型与说明",
				children: [/* @__PURE__ */ I("div", {
					className: "st-director-model-row",
					children: /* @__PURE__ */ I("label", {
						className: "st-director-model-picker",
						children: [/* @__PURE__ */ I("span", { children: "导演模型" }), /* @__PURE__ */ I("select", {
							"aria-label": "选择小剧场导演模型",
							value: p,
							disabled: n,
							onChange: (e) => {
								let n = e.target.value;
								if (!n || n === "default") {
									t.setDirectorModelOverride?.(null);
									return;
								}
								let r = u.find((e) => e.option_id === n);
								r ? t.setDirectorModelOverride?.({
									provider_id: r.provider_id,
									model: r.model ?? null
								}) : t.setDirectorModelOverride?.(n);
							},
							children: [
								/* @__PURE__ */ I("option", {
									value: "default",
									children: m
								}),
								u.map((e) => /* @__PURE__ */ I("option", {
									value: e.option_id,
									children: e.label || `${e.provider_id}${e.model ? ` · ${e.model}` : ""}`
								}, e.option_id)),
								d?.provider_id && !f && /* @__PURE__ */ I("option", {
									value: p,
									children: d.model ? `${d.provider_id} · ${d.model}` : d.provider_id
								})
							]
						})]
					})
				}), /* @__PURE__ */ I("p", {
					className: "st-note",
					children: "闲聊直接对话；需要时自动按需翻看前文/世界书/创作方法。确认采用建议后才会影响后续续写。"
				})]
			}),
			/* @__PURE__ */ I("div", {
				className: "st-director-log",
				children: [
					i.map((i, a) => {
						let o = i.role === "user", s = !!(i.arrangement || i.selection || Array.isArray(i.candidate_diff) && i.candidate_diff.length > 0), c = s ? Q(e.view, i, e.catalog, e.directories) : [], l = Array.isArray(i.management) && i.management.length > 0, u = i.applied_revision != null, d = o ? "" : yr(i.model), f = !o && Array.isArray(i.tool_traces) ? i.tool_traces : [];
						return /* @__PURE__ */ I("article", {
							className: `st-director-msg ${o ? "is-user" : "is-assistant"}`,
							children: [
								/* @__PURE__ */ I("header", {
									className: "st-director-msg-head",
									children: [/* @__PURE__ */ I("h3", { children: [o ? "你" : "小剧场导演", i.optimistic ? " · 刚发出" : ""] }), d && /* @__PURE__ */ I("span", {
										className: "st-model-badge",
										children: d
									})]
								}),
								f.length > 0 && /* @__PURE__ */ I(xr, { traces: f }),
								o ? /* @__PURE__ */ I("div", {
									className: "st-prose",
									children: $(i.text)
								}) : /* @__PURE__ */ I("div", {
									className: "st-prose st-director-prose",
									children: /* @__PURE__ */ I(Pt, { text: $(i.text) })
								}),
								s && /* @__PURE__ */ I("section", {
									className: "st-director-candidate",
									children: [
										/* @__PURE__ */ I("div", {
											className: "st-director-candidate-head",
											children: [/* @__PURE__ */ I("strong", { children: ["建议：", i.arrangement?.mode ? Fe[i.arrangement.mode] : "调整剧场设置"] }), u && /* @__PURE__ */ I("span", {
												className: "st-badge-applied",
												children: `✓ 已采用（r${i.applied_revision}${i.persisted_defaults ? " · 已存为全局默认" : ""}）`
											})]
										}),
										c.length > 0 && /* @__PURE__ */ I("ul", {
											className: "st-diff-list",
											children: c.map((e, t) => /* @__PURE__ */ I("li", {
												"data-kind": e.kind || "change",
												children: e.label
											}, t))
										}),
										!u && /* @__PURE__ */ I("div", {
											className: "st-actions st-director-actions",
											children: [
												/* @__PURE__ */ I("button", {
													type: "button",
													className: "button primary small",
													disabled: n || !i.request_id,
													onClick: () => t.adoptDirectorCandidate(i.request_id, { persistDefaults: !1 }),
													children: "仅应用到本剧场"
												}),
												/* @__PURE__ */ I("button", {
													type: "button",
													className: "button primary small",
													disabled: n || !i.request_id,
													onClick: () => t.adoptDirectorCandidate(i.request_id, { persistDefaults: !0 }),
													children: "应用并存为全局默认"
												}),
												/* @__PURE__ */ I("button", {
													type: "button",
													className: "text-button",
													disabled: n || !i.request_id,
													onClick: async () => {
														await t.previewArrangement(i.arrangement || null, i.request_id) && r(!i.arrangement && i.selection ? "adopt" : "style", { fromDirector: i.request_id });
													},
													children: "在工作台检查完整预览"
												})
											]
										})
									]
								}),
								l && /* @__PURE__ */ I("details", {
									className: "st-director-management",
									children: [
										/* @__PURE__ */ I("summary", { children: [
											"灵体拓展的管理建议（",
											i.management.length,
											" 条，不会自动执行）"
										] }),
										/* @__PURE__ */ I("ul", {
											className: "st-diff-list",
											children: i.management.map((e, t) => /* @__PURE__ */ I("li", { children: e?.reason ? e?.entry_id ? `${e.entry_id}：${e.reason}` : e.reason : e?.detail || e?.summary || e?.title || (typeof e == "string" ? e : "需要到灵体拓展核对的管理建议") }, t))
										}),
										/* @__PURE__ */ I(qe, { data: i.management }),
										/* @__PURE__ */ I("p", {
											className: "st-note",
											children: "请到灵体拓展的资料／对象／字卡管理里自己核对后操作；这里的讨论不会自动抽取或解读。"
										})
									]
								})
							]
						}, i.message_id || a);
					}),
					!i.length && !o && /* @__PURE__ */ I("p", {
						className: "st-empty",
						children: "还没有讨论。可以随便聊聊剧情走向、节奏取舍，或请导演比较现有文风。"
					}),
					o && /* @__PURE__ */ I(Sr, {
						job: a,
						onCancel: (e) => t.cancelRequest(e)
					})
				]
			}),
			/* @__PURE__ */ I(Ye, {
				job: s,
				pending: e.pending,
				onRetry: (e) => t.retryUnsent(e),
				onDismiss: () => t.dismissLastFailedJob()
			}),
			/* @__PURE__ */ I("form", {
				className: "st-composer",
				onSubmit: (e) => {
					e.preventDefault(), t.submit(!0);
				},
				children: [/* @__PURE__ */ I("label", {
					className: "st-field",
					children: ["想和导演说什么", /* @__PURE__ */ I("textarea", {
						rows: "4",
						value: e.directorDraft,
						onChange: (e) => t.setDraft(e.target.value, !0)
					})]
				}), /* @__PURE__ */ I("div", {
					className: "st-composer-actions",
					children: [
						/* @__PURE__ */ I("span", { children: "草稿留在这个分支。" }),
						o && /* @__PURE__ */ I("button", {
							type: "button",
							className: "button small danger",
							onClick: () => t.cancelRequest(a.request_id),
							children: "停止生成"
						}),
						/* @__PURE__ */ I("button", {
							type: "submit",
							className: "button primary",
							disabled: n || !e.directorDraft.trim(),
							children: "发送给导演"
						})
					]
				})]
			})
		]
	});
}
//#endregion
//#region src/sillytavern/MemoryPage.jsx
function wr({ state: e, controller: t, blocked: n }) {
	let [i, a] = M(null), [o, s] = M({
		title: "",
		text: ""
	}), [c, l] = M(!1), [u, d] = M(""), f = e.view, p = f?.memory || {}, m = Array.isArray(p.pages) ? p.pages : [], h = Number.isInteger(p.interval) ? p.interval : 2, g = p.status === "running" || p.status === "rebuilding" || p.status === "save_pending";
	if (S(() => {
		if (!g) return;
		let e = setInterval(() => {
			t.refresh();
		}, 2e3);
		return () => clearInterval(e);
	}, [g, t]), !f) return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: /* @__PURE__ */ I("p", {
			className: "st-note",
			children: "还没有打开小剧场。"
		})
	});
	let _ = Math.max(0, f.message_total - (p.last_message_count || 0)), v = h, y = _ >= v, b = p.status === "rebuilding" ? `正在从头整理（${p.progress?.done || 0}/${p.progress?.total || "?"} 页）…` : p.status === "save_pending" ? "记忆页已收到，等待保存；刷新只会重试保存。" : p.status === "running" ? "正在整理这一页…" : p.status === "failed" ? `上次整理失败：${p.error || "原因未确认"}` : p.updated_at ? `上次整理：${p.updated_at}` : "还没有整理过记忆。", x = Math.max(0, v - _), C = (e) => {
		a(e.page_id), s({
			title: e.title || "",
			text: e.text || ""
		});
	}, w = async () => {
		await t.editMemoryPage(i, o.title, o.text) && (a(null), s({
			title: "",
			text: ""
		}));
	};
	return /* @__PURE__ */ I("div", {
		className: "st-page st-memory-page",
		children: [
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: [
					"小剧场自己的分支记忆。每 ",
					h,
					" 条正文整理一页，发送时会把相关的旧页一起带上；它不会改动来源文件或 DND 手札的记忆。"
				]
			}),
			/* @__PURE__ */ I("dl", {
				className: "st-facts",
				children: [
					/* @__PURE__ */ I("dt", { children: "记忆页" }),
					/* @__PURE__ */ I("dd", { children: [m.length, " 页"] }),
					/* @__PURE__ */ I("dt", { children: "上次整理" }),
					/* @__PURE__ */ I("dd", { children: b }),
					/* @__PURE__ */ I("dt", { children: "下次自动整理" }),
					/* @__PURE__ */ I("dd", { children: g ? "进行中" : _ ? `再 ${x} 条正文` : `再 ${v} 条正文` })
				]
			}),
			/* @__PURE__ */ I("div", {
				className: "st-actions",
				children: [
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button primary",
						disabled: n || g || !y,
						onClick: () => void t.extractMemory(),
						children: g ? "正在整理…" : y ? `整理下一段 ${h} 条` : "没有未整理正文"
					}),
					/* @__PURE__ */ I("label", {
						className: "st-compact-field",
						children: ["整理间隔", /* @__PURE__ */ I("select", {
							value: h,
							disabled: n || g,
							onChange: (e) => void t.setMemoryInterval(Number(e.target.value)),
							children: [
								2,
								3,
								5,
								10
							].map((e) => /* @__PURE__ */ I("option", {
								value: e,
								children: [
									"每 ",
									e,
									" 条"
								]
							}, e))
						})]
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						disabled: n || g,
						onClick: () => l(!0),
						children: "从头整理记忆"
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						disabled: e.loading,
						onClick: () => void t.refresh(),
						children: "刷新状态"
					})
				]
			}),
			c && /* @__PURE__ */ I("div", {
				className: "st-delete-confirm",
				role: "alertdialog",
				"aria-label": "从头整理记忆",
				children: [/* @__PURE__ */ I("p", { children: [
					"会清空当前分支已有的记忆页，从第 1 条正文重新分页整理；每 ",
					v,
					" 条正文调用一次记忆模型。正文和来源不会被删，但旧记忆页的编辑会被替换。"
				] }), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [/* @__PURE__ */ I("button", {
						type: "button",
						className: "button danger",
						disabled: g,
						onClick: () => {
							l(!1), t.rebuildMemory();
						},
						children: "确认从头整理"
					}), /* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						onClick: () => l(!1),
						children: "取消"
					})]
				})]
			}),
			p.status === "failed" && /* @__PURE__ */ I("p", {
				className: "st-warning",
				role: "status",
				children: b
			}),
			p.status === "save_pending" && /* @__PURE__ */ I("p", {
				className: "st-warning",
				role: "status",
				children: p.error || b
			}),
			/* @__PURE__ */ I("div", {
				className: "st-memory-pages",
				children: [m.map((c) => /* @__PURE__ */ I("article", {
					className: "st-memory-card",
					children: i === c.page_id ? /* @__PURE__ */ I(r, { children: [
						/* @__PURE__ */ I("label", {
							className: "st-field",
							children: ["标题", /* @__PURE__ */ I("input", {
								value: o.title,
								onChange: (e) => s({
									...o,
									title: e.target.value
								})
							})]
						}),
						/* @__PURE__ */ I("label", {
							className: "st-field",
							children: ["正文", /* @__PURE__ */ I("textarea", {
								rows: "7",
								value: o.text,
								onChange: (e) => s({
									...o,
									text: e.target.value
								})
							})]
						}),
						/* @__PURE__ */ I("div", {
							className: "st-actions",
							children: [/* @__PURE__ */ I("button", {
								type: "button",
								className: "button primary",
								disabled: e.pending || !o.title.trim() || !o.text.trim(),
								onClick: () => void w(),
								children: "保存这一页"
							}), /* @__PURE__ */ I("button", {
								type: "button",
								className: "button",
								onClick: () => a(null),
								children: "取消"
							})]
						})
					] }) : /* @__PURE__ */ I(r, { children: [
						/* @__PURE__ */ I("header", { children: [/* @__PURE__ */ I("h3", { children: c.title || "未命名记忆" }), /* @__PURE__ */ I("small", { children: [
							c.created_at || "",
							c.message_start == null ? "" : ` · 消息 ${c.message_start + 1}–${c.message_end}`,
							c.edited ? " · 已编辑" : ""
						] })] }),
						/* @__PURE__ */ I("p", { children: c.text || "" }),
						/* @__PURE__ */ I("div", {
							className: "st-actions",
							children: [/* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button",
								disabled: n || g,
								onClick: () => C(c),
								children: "编辑这一页"
							}), u === c.page_id ? /* @__PURE__ */ I(r, { children: [
								/* @__PURE__ */ I("span", {
									className: "st-warning",
									children: "删除这一页？索引和这次上下文会一起移除。"
								}),
								/* @__PURE__ */ I("button", {
									type: "button",
									className: "button danger",
									disabled: e.pending,
									onClick: async () => {
										await t.deleteMemoryPage(c.page_id) && d("");
									},
									children: "确认删除"
								}),
								/* @__PURE__ */ I("button", {
									type: "button",
									className: "button",
									onClick: () => d(""),
									children: "取消"
								})
							] }) : /* @__PURE__ */ I("button", {
								type: "button",
								className: "text-button danger",
								disabled: n || g,
								onClick: () => d(c.page_id),
								children: "删除这一页"
							})]
						})
					] })
				}, c.page_id)), !m.length && /* @__PURE__ */ I("p", {
					className: "st-empty",
					children: [
						"还没有记忆页。点「整理下一段 N 条」先收一页，或「从头整理记忆」把整条分支重新分页；之后每 ",
						h,
						" 条正文会自动整理。"
					]
				})]
			})
		]
	});
}
//#endregion
//#region src/sillytavern/RequestsPage.jsx
function Tr(e) {
	return !Array.isArray(e) || !e.length ? "" : e.map((e) => typeof e == "string" ? e : e?.name || e?.filename || e?.title || e?.kind || "").filter(Boolean).join("、");
}
function Er({ state: e, controller: t }) {
	let n = e.attempt || e.view?.active_job, i = n?.request_id || "", [a, o] = M(""), s = e.requestHistory, c = (s?.items || []).find((e) => e.request_id === a), l = e.requestDetail?.job?.request_id === (a || i || e.request?.job?.request_id) ? e.requestDetail : e.request, u = a ? e.requestDetail?.job?.request_id === a ? e.requestDetail.job : c : n || e.request?.job || l?.job, d = l && u && l.job?.request_id === u.request_id ? l : null, f = typeof d?.result?.raw_text == "string" ? d.result.raw_text : "", p = u?.operation !== "discuss" && f.trim().length > 0, [m, h] = M(!1), g = j(""), _ = [...e.view?.receipts || []].reverse().find((e) => [
		"send",
		"discuss",
		"reroll"
	].includes(e.operation)), v = i || _?.request_id || "";
	return S(() => {
		o(""), g.current = "", t.loadRequestHistory(0);
	}, [e.view?.scope?.theater_id, e.view?.scope?.branch_id]), S(() => {
		!a && v && g.current !== v && (g.current = v, t.checkRequest(v, { detail: !0 }));
	}, [v, a]), /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: "这里可以查看本分支的发送记录。已完成记录只读；查询排队中的任务会继续已登记的请求。"
			}),
			i && a && /* @__PURE__ */ I("button", {
				type: "button",
				className: "button small",
				onClick: () => {
					o(""), t.checkRequest(i, { detail: !0 });
				},
				children: "查看正在处理的请求"
			}),
			/* @__PURE__ */ I("div", {
				className: "st-request-history",
				"aria-label": "发送记录",
				children: [
					/* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [/* @__PURE__ */ I("strong", { children: [
							"发送记录（",
							s?.total || 0,
							"）"
						] }), /* @__PURE__ */ I("button", {
							type: "button",
							className: "text-button",
							disabled: e.requestHistoryLoading,
							onClick: () => t.loadRequestHistory(s?.offset || 0),
							children: "刷新记录"
						})]
					}),
					e.requestHistoryError && /* @__PURE__ */ I("p", {
						className: "st-error-text",
						role: "alert",
						children: e.requestHistoryError
					}),
					(s?.items || []).map((e, n) => /* @__PURE__ */ I("p", { children: /* @__PURE__ */ I("button", {
						type: "button",
						className: "text-button",
						"aria-pressed": a === e.request_id,
						onClick: () => {
							o(e.request_id), t.loadRequestDetails(e.request_id);
						},
						children: [
							ze[e.operation] || "请求",
							" · ",
							e.created_at || `记录 ${n + 1}`,
							" · ",
							Le[e.status] || e.status
						]
					}) }, e.request_id || n)),
					s && /* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								disabled: e.requestHistoryLoading || s.offset <= 0,
								onClick: () => t.loadRequestHistory(Math.max(0, s.offset - 20)),
								children: "上一页"
							}),
							/* @__PURE__ */ I("span", { children: [
								s.total ? s.offset + 1 : 0,
								"–",
								Math.min(s.total, s.offset + s.items.length),
								" / ",
								s.total
							] }),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								disabled: e.requestHistoryLoading || s.offset + s.items.length >= s.total,
								onClick: () => t.loadRequestHistory(s.offset + 20),
								children: "下一页"
							})
						]
					})
				]
			}),
			u && /* @__PURE__ */ I("div", {
				className: "st-job",
				children: [
					/* @__PURE__ */ I("strong", { children: [
						ze[u.operation] || "请求",
						" · ",
						Le[u.status] || u.status
					] }),
					/* @__PURE__ */ I("small", { children: u.created_at || "" }),
					U(u) && /* @__PURE__ */ I("button", {
						type: "button",
						className: "button small danger",
						onClick: () => t.cancelRequest(u.request_id),
						children: "停止生成"
					}),
					/* @__PURE__ */ I("button", {
						type: "button",
						className: "button small",
						onClick: () => a ? t.loadRequestDetails(u.request_id) : t.checkRequest(u.request_id, { detail: !0 }),
						children: "查这次结果"
					})
				]
			}),
			e.request?.persistence?.state === "pending" && /* @__PURE__ */ I("p", {
				className: "st-warning",
				role: "status",
				children: e.request.persistence.detail
			}),
			u?.error && /* @__PURE__ */ I("p", {
				className: "st-error-text",
				role: "alert",
				children: u.error.detail === "RemoteProtocolError" ? "模型连接被远端提前断开，没有收到完整回复；可以重试，但可能重复计费。" : String(u.error.detail || "").startsWith("超过 ") && p ? `模型生成超时；已经收到 ${f.length} 字，但还没有完整的收尾。可以保存这段未完成回复。` : u.error.detail || $(u.error)
			}),
			p && (u?.status === "failed" || u?.status === "interrupted") && /* @__PURE__ */ I(r, { children: m ? /* @__PURE__ */ I("div", {
				className: "st-delete-confirm",
				role: "alertdialog",
				"aria-label": "保存部分回复",
				children: [/* @__PURE__ */ I("p", { children: [
					"把已经收到的 ",
					f.length,
					" 字保存为这一拍？它可能停在半句，之后仍可从这条消息分支或重 Roll。"
				] }), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [/* @__PURE__ */ I("button", {
						type: "button",
						className: "button primary",
						disabled: e.pending,
						onClick: async () => {
							await t.acceptPartial(u.request_id) && h(!1);
						},
						children: "保存这段未完成回复"
					}), /* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						onClick: () => h(!1),
						children: "取消"
					})]
				})]
			}) : /* @__PURE__ */ I("button", {
				type: "button",
				className: "button small",
				disabled: e.pending,
				onClick: () => h(!0),
				children: [
					"保存已收到的 ",
					f.length,
					" 字（未完成）"
				]
			}) }),
			!p && (u?.status === "failed" || u?.status === "interrupted") && [
				"ST_JOB_START_FAILED",
				"ST_JOB_RESUME_FAILED",
				"ST_WORKER_LOST",
				"ST_RESULT_UNKNOWN",
				"ST_MODEL_FAILED",
				"ST_CANCELLED_BY_USER"
			].includes(u.error?.code) && /* @__PURE__ */ I("button", {
				type: "button",
				className: "button small",
				disabled: e.pending,
				onClick: () => void t.retryUnsent(u.request_id),
				children: [
					"ST_WORKER_LOST",
					"ST_RESULT_UNKNOWN",
					"ST_MODEL_FAILED"
				].includes(u.error?.code) ? "重试这条（连接/结果未知，可能重复计费；不会多一条输入）" : "重试这条（未发送，不会多一条输入；会再调用模型）"
			}),
			d?.assembly && /* @__PURE__ */ I(r, { children: [
				/* @__PURE__ */ I("dl", {
					className: "st-facts",
					children: [
						/* @__PURE__ */ I("dt", { children: "送入模型" }),
						/* @__PURE__ */ I("dd", { children: [
							d.assembly.character_count ?? "未提供",
							" 字 · ",
							d.assembly.messages?.length || 0,
							" 条消息"
						] }),
						/* @__PURE__ */ I("dt", { children: "模型回复" }),
						/* @__PURE__ */ I("dd", { children: typeof d.result?.raw_text == "string" ? `${d.result.raw_text.length} 字` : "未提供" })
					]
				}),
				/* @__PURE__ */ I(Jt, { values: d.assembly.unsupported }),
				/* @__PURE__ */ I(Yt, { records: d.assembly.worldbook }),
				/* @__PURE__ */ I("details", { children: [/* @__PURE__ */ I("summary", { children: [
					"实际发出去的消息（",
					d.assembly.messages?.length || 0,
					" 条）"
				] }), (d.assembly.messages || []).map((e, t) => {
					let n = Tr(e.sources);
					return /* @__PURE__ */ I("details", {
						className: "st-assembly-message",
						children: [
							/* @__PURE__ */ I("summary", { children: [
								t + 1,
								". ",
								e.role,
								" · ",
								e.slot || "正文"
							] }),
							/* @__PURE__ */ I("pre", { children: $(e.content) }),
							n && /* @__PURE__ */ I("small", { children: ["来源：", n] }),
							e.sources?.length > 0 && /* @__PURE__ */ I(qe, {
								data: e.sources,
								label: "查看来源数据"
							})
						]
					}, t);
				})] }),
				/* @__PURE__ */ I(qe, { data: {
					job: u,
					sources: d.assembly.sources,
					marker_status: d.assembly.marker_status,
					author_note: d.assembly.author_note,
					macro_replacements: d.assembly.macro_replacements,
					parameters: d.assembly.parameters
				} })
			] }),
			d?.result && (typeof d.result.raw_text == "string" ? /* @__PURE__ */ I("details", { children: [/* @__PURE__ */ I("summary", { children: "模型原文" }), /* @__PURE__ */ I("pre", { children: d.result.raw_text })] }) : /* @__PURE__ */ I(qe, {
				data: d.result,
				label: "查看模型返回数据"
			})),
			!u && /* @__PURE__ */ I("p", {
				className: "st-empty",
				children: "还没有发送过。导入、保存、接续和查看资料都不会调用模型。"
			}),
			(e.view?.receipts || []).length > 0 && /* @__PURE__ */ I("details", { children: [
				/* @__PURE__ */ I("summary", { children: [
					"这个分支的保存记录（",
					e.view.receipts.length,
					" 条）"
				] }),
				/* @__PURE__ */ I("ul", {
					className: "st-diff-list",
					children: e.view.receipts.map((e, t) => /* @__PURE__ */ I("li", { children: [
						ze[e.operation] || e.operation || "保存",
						e.revision == null ? "" : ` · r${e.revision}`,
						e.created_at ? ` · ${e.created_at}` : ""
					] }, t))
				}),
				/* @__PURE__ */ I(qe, { data: e.view.receipts })
			] })
		]
	});
}
//#endregion
//#region src/sillytavern/StSourcesPage.jsx
function Dr({ state: e, controller: t, blocked: n, go: i }) {
	let [a, o] = M("chat"), [s, c] = M(""), l = e.stSources;
	S(() => {
		l || t.listStSources();
	}, []);
	let u = l?.groups || {}, d = (u[a]?.items || []).filter((e) => !s || e.name.toLowerCase().includes(s.toLowerCase())), f = Object.values(u).reduce((e, t) => e + (t?.count || 0), 0);
	return /* @__PURE__ */ I("div", {
		className: "st-page",
		children: [
			/* @__PURE__ */ I("p", {
				className: "st-note",
				children: "直接读本机酒馆目录，不用再从文件对话框里找。选一个文件就导入并保存。"
			}),
			/* @__PURE__ */ I("div", {
				className: "st-st-root",
				children: [/* @__PURE__ */ I("span", { children: l?.ok ? l.root : l?.error?.detail || "正在读取酒馆目录…" }), /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					disabled: e.importing,
					onClick: () => t.chooseStRoot(),
					children: "换一个目录"
				})]
			}),
			l?.ok === !1 && /* @__PURE__ */ I("div", {
				className: "st-actions",
				children: /* @__PURE__ */ I("button", {
					type: "button",
					className: "button",
					onClick: () => t.chooseStRoot(),
					children: "选择酒馆目录"
				})
			}),
			l?.ok && /* @__PURE__ */ I(r, { children: [
				/* @__PURE__ */ I("div", {
					className: "st-segmented",
					role: "group",
					"aria-label": "资料类型",
					children: Object.entries(Me).map(([e, t]) => /* @__PURE__ */ I("button", {
						type: "button",
						"aria-pressed": a === e,
						onClick: () => {
							o(e), c("");
						},
						children: [
							t,
							" ",
							u[e]?.count ? `(${u[e].count})` : ""
						]
					}, e))
				}),
				/* @__PURE__ */ I("label", {
					className: "st-field",
					children: ["找文件", /* @__PURE__ */ I("input", {
						value: s,
						onChange: (e) => c(e.target.value),
						placeholder: "输入名字的一部分"
					})]
				}),
				d.length === 0 && /* @__PURE__ */ I("p", {
					className: "st-note",
					children: s ? "没有匹配的文件。" : "这个目录里还没有这类文件。"
				}),
				/* @__PURE__ */ I("ul", {
					className: "st-source-rows",
					children: d.map((r) => /* @__PURE__ */ I("li", { children: /* @__PURE__ */ I("div", {
						className: "st-st-row",
						children: [/* @__PURE__ */ I("div", {
							className: "st-st-meta",
							children: [/* @__PURE__ */ I("strong", { children: r.name }), /* @__PURE__ */ I("small", { children: r.detail })]
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "button small",
							disabled: e.importing || n,
							onClick: async () => {
								await t.importFile(a, null, r.id), i("home");
							},
							children: e.importing ? "导入中…" : "导入"
						})]
					}) }, r.id))
				}),
				u[a]?.truncated && /* @__PURE__ */ I("p", {
					className: "st-note",
					children: [
						"这一类文件太多，只列出最近修改的 ",
						u[a].items.length,
						" 个。"
					]
				}),
				f === 0 && /* @__PURE__ */ I("p", {
					className: "st-note",
					children: "目录在，但四类文件都是空的；确认选的是酒馆的 data/default-user 目录。"
				})
			] }),
			/* @__PURE__ */ I("div", {
				className: "st-actions",
				children: /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					onClick: () => i("home"),
					children: "返回资料"
				})
			})
		]
	});
}
//#endregion
//#region src/sillytavern/SillyTavernPanel.jsx
var Or = Object.freeze({
	hasApi: !1,
	activeTray: null,
	openTray: () => {},
	closeTray: () => {},
	counts: {
		omen: 0,
		emergence: 0,
		companion: 0,
		thread: 0,
		total: 0
	},
	visibleItems: [],
	standbyThread: null,
	activeThreads: [],
	resolvedThreads: []
}), kr = typeof an == "function" ? an : () => Or, Ar = typeof ln == "function" ? ln : () => null, jr = typeof dn == "function" ? dn : () => null, Mr = [
	{
		id: "director",
		label: "导演"
	},
	{
		id: "adopt",
		label: "世界书"
	},
	{
		id: "style",
		label: "预设与文风"
	},
	{
		id: "memory",
		label: "记忆"
	},
	{
		id: "home",
		label: "资料库"
	}
], Nr = {
	home: "资料库",
	source: "资料详情",
	adopt: "世界书与接续",
	style: "预设与文风",
	director: "导演",
	memory: "记忆",
	requests: "发送记录",
	st: "从酒馆导入"
}, Pr = "(max-width: 1180px), (pointer: coarse), (hover: none), (max-width: 1440px) and (max-height: 560px)", Fr = (e) => typeof window < "u" && typeof window.matchMedia == "function" && !!window.matchMedia(e)?.matches, Ir = "tidemark/ui-preferences/party-hotbar/1";
function Lr() {
	if (typeof document < "u" && document?.documentElement?.dataset?.skinPolarity === "nocturne") return "nocturne";
	try {
		if (JSON.parse(globalThis.localStorage?.getItem(Ir) || "null")?.skinPolarity === "nocturne") return "nocturne";
	} catch {}
	return "vellum";
}
function Rr({ controller: e, onOpenSettings: t = () => {}, request: n, requestAudio: i, shellBridge: a = null }) {
	let o = N(e.subscribe, e.getSnapshot, e.getSnapshot), s = !!a, [c, l] = M(() => Fr(Pr)), [u, d] = M(() => ({
		open: s ? !1 : typeof window > "u" || !window.matchMedia || !Fr(Pr),
		page: "home",
		params: null
	})), [f, p] = M(() => s ? !1 : typeof window > "u" || !window.matchMedia || !Fr(Pr)), [m, h] = M(!1), [g, _] = M(null), [v, y] = M(""), [b, x] = M("blank"), [C, w] = M(!1), [T, E] = M(!1), [D, O] = M(""), [k, A] = M(""), [P, F] = M(Lr), L = j(null), R = j(null), z = j(null), B = j(null), V = j({
		drawer: !1,
		toc: !1
	}), H = kr({
		view: o.view,
		state: o,
		controller: e,
		request: n
	}), ee = !!a?.companionOpen;
	S(() => (e.start(), () => e.dispose()), [e]), S(() => {
		ee && d((e) => e.open ? {
			...e,
			open: !1
		} : e);
	}, [ee]), S(() => {
		if (typeof window > "u" || !window.matchMedia) return;
		let e = window.matchMedia(Pr);
		if (!e) return;
		let t = () => {
			let t = !!e.matches;
			l(t), t ? (p(!1), d((e) => e.open ? {
				...e,
				open: !1
			} : e)) : h(!1);
		};
		return e.addEventListener?.("change", t), () => e.removeEventListener?.("change", t);
	}, []), S(() => {
		let t = (t) => {
			t.key !== "Escape" || t.defaultPrevented || C || typeof document < "u" && document.querySelector?.("dialog[open], .st-wb-overlay") || (o.original ? e.closeOriginal() : H.activeTray ? H.closeTray() : m || g || T ? (h(!1), _(null), y(""), E(!1)) : u.open && typeof document < "u" && B.current?.contains?.(document.activeElement) ? d((e) => e.open ? {
				...e,
				open: !1
			} : e) : f && (Fr(Pr) || s) ? p(!1) : d((e) => e.open ? {
				...e,
				open: !1
			} : e));
		};
		return window.addEventListener("keydown", t), () => window.removeEventListener("keydown", t);
	}, [
		e,
		o.original,
		C,
		H.activeTray,
		m,
		g,
		T,
		f,
		u.open,
		s
	]), S(() => {
		d((e) => e.open && e.page === "source" ? {
			...e,
			page: "home",
			params: null
		} : e);
	}, [o.view?.scope?.theater_id, o.view?.scope?.branch_id]), S(() => {
		_(null), y(""), x("blank"), E(!1), h(!1);
	}, [o.view?.scope?.theater_id, o.view?.scope?.branch_id]), S(() => {
		O(o.query || "");
	}, [o.query]), S(() => {
		o.importResult && (h(!1), Fr(Pr) && (_(null), y(""), E(!1), p(!1)), d({
			open: !0,
			page: "home",
			params: null
		}));
	}, [o.importResult]);
	let W = o.view, te = !!(W && f), ne = c && (te || u.open);
	S(() => {
		let e = V.current, t = !!(c && u.open), n = !!(c && te);
		c && (!e.drawer && t ? (B.current?.querySelector?.(".st-drawer-tab.is-active, .st-drawer-close, button") || B.current)?.focus?.() : !e.toc && n ? (z.current?.querySelector?.(".st-toc-collapse, input, button") || z.current)?.focus?.() : e.drawer && !t && !n ? R.current?.focus?.() : e.toc && !n && !t && L.current?.focus?.()), V.current = {
			drawer: t,
			toc: n
		};
	}, [
		c,
		u.open,
		te
	]);
	let G = !W || o.pending || o.loading || !!o.attempt || U(W?.active_job), K = o.loading || o.pending || !!o.attempt || U(W?.active_job), re = !!(g || T), ie = m || re, ae = W?.warnings?.length || 0, oe = a?.skinPolarity === "nocturne" ? "nocturne" : a?.skinPolarity === "vellum" ? "vellum" : P, se = () => {
		if (typeof a?.onTogglePolarity == "function") {
			a.onTogglePolarity();
			return;
		}
		let e = oe === "nocturne" ? "vellum" : "nocturne";
		F(e), typeof document < "u" && document?.documentElement?.dataset && (document.documentElement.dataset.skinPolarity = e);
		try {
			let t = JSON.parse(globalThis.localStorage?.getItem(Ir) || "null"), n = t && typeof t == "object" ? t : { version: 1 };
			globalThis.localStorage?.setItem(Ir, JSON.stringify({
				...n,
				skinPolarity: e
			}));
		} catch {}
	}, q = (e, t = null) => {
		h(!1), ee && a?.onCloseCompanion?.(), Fr(Pr) && (_(null), y(""), E(!1), p(!1)), d({
			open: !0,
			page: e,
			params: t
		});
	}, J = () => d((e) => ({
		...e,
		open: !1
	})), Y = () => {
		let e = !f;
		e && (h(!1), (Fr(Pr) || s) && (_(null), y(""), E(!1), Fr(Pr) && d((e) => e.open ? {
			...e,
			open: !1
		} : e))), p(e);
	}, X = () => {
		ie ? (h(!1), _(null), y(""), E(!1)) : ((Fr(Pr) || s) && (_(null), y(""), E(!1), p(!1), Fr(Pr) && d((e) => e.open ? {
			...e,
			open: !1
		} : e)), h(!0));
	}, Z = u.page, le = Mr.some((e) => e.id === Z) ? Z : "home", ue = async (t) => {
		t.preventDefault();
		let n = g, r = v.trim() || (n === "theater" ? "新小剧场" : "新分支");
		_(null), y(""), h(!1), n === "theater" ? await e.create(r, W && b !== "blank" ? { copy: b } : {}) : n === "branch" && await e.write("branch", { title: r }), x("blank");
	}, de = !!(te || s && !c && ie);
	return /* @__PURE__ */ I("main", {
		className: [
			"st-surface",
			s ? "has-shell-bridge" : "",
			u.open ? "is-drawer-open" : "",
			m ? "is-mobile-tools-open" : "",
			re ? "has-active-prompt" : "",
			te ? "is-toc-open" : ""
		].filter(Boolean).join(" "),
		"aria-label": "独立小剧场",
		"data-skin-polarity": oe,
		"data-companion": ee ? "open" : "closed",
		"data-tray": H.activeTray || "none",
		"data-left-drawer": de ? "open" : "closed",
		"data-right-drawer": u.open ? "open" : "closed",
		children: [
			s && /* @__PURE__ */ I(r, { children: [
				/* @__PURE__ */ I("div", {
					className: "st-a-decor",
					"aria-hidden": "true",
					children: [
						/* @__PURE__ */ I("div", { className: "a-corridor-step-light" }),
						/* @__PURE__ */ I("div", { className: "a-corridor-step-foot-l" }),
						/* @__PURE__ */ I("div", { className: "a-corridor-step-mid" }),
						/* @__PURE__ */ I("div", { className: "a-corridor-step-deep" }),
						/* @__PURE__ */ I("div", { className: "a-corridor-hatch-upper" }),
						/* @__PURE__ */ I("div", { className: "a-corridor-hatch-mid" }),
						/* @__PURE__ */ I("div", { className: "a-stele-hatch" }),
						/* @__PURE__ */ I("div", { className: "a-stele-bg" }),
						/* @__PURE__ */ I("svg", {
							className: "a-stele-shrine-lines",
							viewBox: "0 0 252 312",
							fill: "none",
							children: [
								/* @__PURE__ */ I("path", {
									d: "M5 20 V5 H20 M8 15 V8 H15",
									stroke: "var(--stele-rule-bright)",
									strokeWidth: "1"
								}),
								/* @__PURE__ */ I("path", {
									d: "M232 5 H247 V20 M237 8 H244 V15",
									stroke: "var(--stele-rule-bright)",
									strokeWidth: "1"
								}),
								/* @__PURE__ */ I("path", {
									d: "M5 292 V307 H20 M8 297 V304 H15",
									stroke: "var(--stele-rule-bright)",
									strokeWidth: "1"
								}),
								/* @__PURE__ */ I("path", {
									d: "M232 307 H247 V292 M237 304 H244 V297",
									stroke: "var(--stele-rule-bright)",
									strokeWidth: "1"
								})
							]
						}),
						/* @__PURE__ */ I("svg", {
							className: "a-ward-corridor-svg",
							viewBox: "0 0 252 516",
							fill: "none",
							children: [
								/* @__PURE__ */ I("line", {
									x1: "20",
									y1: "22",
									x2: "158",
									y2: "22",
									stroke: "var(--rule-mid)",
									strokeWidth: "1"
								}),
								/* @__PURE__ */ I("line", {
									x1: "20",
									y1: "22",
									x2: "20",
									y2: "30",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.4"
								}),
								/* @__PURE__ */ I("path", {
									d: "M36 22 V17 M52 22 V18 M68 22 V17 M84 22 V18 M100 22 V17 M116 22 V18 M132 22 V17 M148 22 V18",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("text", {
									x: "20",
									y: "40",
									fontFamily: "Sylfaen, Palatino Linotype, Georgia, serif",
									fontSize: "9.5",
									letterSpacing: "1.6",
									fill: "var(--ink-sub)",
									children: "MERIDIAN · IV"
								}),
								/* @__PURE__ */ I("line", {
									x1: "20",
									y1: "48",
									x2: "146",
									y2: "48",
									stroke: "var(--rule-hair)",
									strokeWidth: "0.8",
									strokeDasharray: "4 3"
								}),
								/* @__PURE__ */ I("g", { children: [
									/* @__PURE__ */ I("line", {
										x1: "82",
										y1: "74",
										x2: "234",
										y2: "74",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.5"
									}),
									/* @__PURE__ */ I("line", {
										x1: "82",
										y1: "74",
										x2: "82",
										y2: "85",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "234",
										y1: "74",
										x2: "234",
										y2: "85",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "82",
										y1: "184",
										x2: "234",
										y2: "184",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.5"
									}),
									/* @__PURE__ */ I("line", {
										x1: "82",
										y1: "173",
										x2: "82",
										y2: "184",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "234",
										y1: "173",
										x2: "234",
										y2: "184",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "90",
										y1: "84",
										x2: "90",
										y2: "154",
										stroke: "var(--rule-strong)",
										strokeWidth: "1.1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "98",
										y1: "90",
										x2: "98",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "106",
										y1: "84",
										x2: "106",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "115",
										y1: "94",
										x2: "115",
										y2: "154",
										stroke: "var(--rule-strong)",
										strokeWidth: "1.1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "123",
										y1: "84",
										x2: "123",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "131",
										y1: "90",
										x2: "131",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("rect", {
										x: "142",
										y: "82",
										width: "4",
										height: "74",
										fill: "var(--axis-ink)"
									}),
									/* @__PURE__ */ I("rect", {
										x: "150",
										y: "82",
										width: "3",
										height: "74",
										fill: "var(--cinnabar-pin)"
									}),
									/* @__PURE__ */ I("line", {
										x1: "162",
										y1: "84",
										x2: "162",
										y2: "154",
										stroke: "var(--rule-strong)",
										strokeWidth: "1.1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "170",
										y1: "92",
										x2: "170",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "178",
										y1: "84",
										x2: "178",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "187",
										y1: "94",
										x2: "187",
										y2: "154",
										stroke: "var(--rule-strong)",
										strokeWidth: "1.1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "195",
										y1: "84",
										x2: "195",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "204",
										y1: "90",
										x2: "204",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "213",
										y1: "84",
										x2: "213",
										y2: "154",
										stroke: "var(--rule-strong)",
										strokeWidth: "1.1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "222",
										y1: "92",
										x2: "222",
										y2: "154",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("rect", {
										x: "108",
										y: "159",
										width: "100",
										height: "19",
										fill: "var(--stele-bg)",
										stroke: "var(--rule-mid)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "102",
										y1: "168.5",
										x2: "108",
										y2: "168.5",
										stroke: "var(--axis-ink)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "208",
										y1: "168.5",
										x2: "214",
										y2: "168.5",
										stroke: "var(--axis-ink)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("text", {
										x: "158",
										y: "172.5",
										textAnchor: "middle",
										fontFamily: "Sylfaen, Palatino Linotype, Georgia, serif",
										fontSize: "10.5",
										letterSpacing: "1.4",
										fill: "var(--stele-ink)",
										children: "Τ · CCC · 300"
									})
								] }),
								/* @__PURE__ */ I("g", { children: [
									/* @__PURE__ */ I("path", {
										d: "M84 218 V204 H98",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.3"
									}),
									/* @__PURE__ */ I("path", {
										d: "M218 204 H232 V218",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.3"
									}),
									/* @__PURE__ */ I("path", {
										d: "M84 342 V356 H98",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.3"
									}),
									/* @__PURE__ */ I("path", {
										d: "M218 356 H232 V342",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.3"
									}),
									/* @__PURE__ */ I("path", {
										d: "M199.5 256.4 A48 48 0 1 0 199.5 303.6",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("path", {
										d: "M195.8 263.8 A42 42 0 1 0 195.8 296.2",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.9"
									}),
									/* @__PURE__ */ I("rect", {
										x: "193",
										y: "260",
										width: "5",
										height: "5",
										fill: "var(--step-deep)",
										stroke: "var(--axis-ink)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("rect", {
										x: "193",
										y: "295",
										width: "5",
										height: "5",
										fill: "var(--step-deep)",
										stroke: "var(--axis-ink)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("path", {
										d: "M185.2 272.2 A28 28 0 1 0 185.2 287.8",
										stroke: "var(--rule-strong)",
										strokeWidth: "1",
										strokeDasharray: "4.2 3.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "158",
										y1: "234",
										x2: "158",
										y2: "241",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "158",
										y1: "319",
										x2: "158",
										y2: "326",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "112",
										y1: "280",
										x2: "119",
										y2: "280",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "125.5",
										y1: "247.5",
										x2: "130.5",
										y2: "252.5",
										stroke: "var(--rule-mid)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "125.5",
										y1: "312.5",
										x2: "130.5",
										y2: "307.5",
										stroke: "var(--rule-mid)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("line", {
										x1: "139",
										y1: "292",
										x2: "191",
										y2: "258",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.35"
									}),
									/* @__PURE__ */ I("polygon", {
										points: "193,256.8 186.5,258.4 189.2,262.4",
										fill: "var(--axis-ink)"
									}),
									/* @__PURE__ */ I("polygon", {
										points: "158,271.5 159.9,278.1 166.5,280 159.9,281.9 158,288.5 156.1,281.9 149.5,280 156.1,278.1",
										fill: "var(--cinnabar-pin)"
									}),
									/* @__PURE__ */ I("rect", {
										x: "156.6",
										y: "278.6",
										width: "2.8",
										height: "2.8",
										transform: "rotate(45 158 280)",
										fill: "var(--paper-pure)"
									}),
									/* @__PURE__ */ I("polygon", {
										points: "102,222 102.9,225.1 106,226 102.9,226.9 102,230 101.1,226.9 98,226 101.1,225.1",
										fill: "var(--axis-ink)"
									}),
									/* @__PURE__ */ I("path", {
										d: "M213 226 H219 M216 223 V229",
										stroke: "var(--rule-strong)",
										strokeWidth: "0.95"
									}),
									/* @__PURE__ */ I("path", {
										d: "M99 334 H105 M102 331 V337",
										stroke: "var(--rule-strong)",
										strokeWidth: "0.95"
									}),
									/* @__PURE__ */ I("rect", {
										x: "112",
										y: "338",
										width: "92",
										height: "18",
										fill: "var(--stele-bg)",
										stroke: "var(--rule-mid)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("text", {
										x: "158",
										y: "350.5",
										textAnchor: "middle",
										fontFamily: "Sylfaen, Palatino Linotype, Georgia, serif",
										fontSize: "10",
										letterSpacing: "1.3",
										fill: "var(--stele-ink)",
										children: "Π · LXXX · 80"
									})
								] }),
								/* @__PURE__ */ I("g", { children: [
									/* @__PURE__ */ I("rect", {
										x: "52",
										y: "382",
										width: "13",
										height: "13",
										fill: "var(--paper-pure)",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.3"
									}),
									/* @__PURE__ */ I("rect", {
										x: "55.5",
										y: "385.5",
										width: "6",
										height: "6",
										fill: "var(--axis-ink)"
									}),
									/* @__PURE__ */ I("rect", {
										x: "70",
										y: "382",
										width: "13",
										height: "13",
										fill: "transparent",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.1"
									}),
									/* @__PURE__ */ I("text", {
										x: "92",
										y: "392.2",
										fontFamily: "Sylfaen, Palatino Linotype, Georgia, serif",
										fontSize: "10.5",
										fontWeight: "bold",
										letterSpacing: "1.2",
										fill: "var(--ink-heavy)",
										children: "Γ · III (3)"
									}),
									/* @__PURE__ */ I("line", {
										x1: "154",
										y1: "388.5",
										x2: "222",
										y2: "388.5",
										stroke: "var(--rule-mid)",
										strokeWidth: "1"
									}),
									/* @__PURE__ */ I("rect", {
										x: "48",
										y: "410",
										width: "174",
										height: "54",
										fill: "var(--rule-mid)",
										opacity: "0.35"
									}),
									/* @__PURE__ */ I("rect", {
										x: "44",
										y: "406",
										width: "174",
										height: "54",
										fill: "var(--stele-bg)",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.5"
									}),
									/* @__PURE__ */ I("rect", {
										x: "48.5",
										y: "410.5",
										width: "165",
										height: "45",
										fill: "none",
										stroke: "var(--stele-rule-bright)",
										strokeWidth: "0.95"
									}),
									/* @__PURE__ */ I("path", {
										d: "M44 406 H39 M44 406 V401 M218 406 H223 M218 406 V401 M44 460 H39 M44 460 V465 M218 460 H223 M218 460 V465",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("polygon", {
										points: "60,428 61.1,431.9 65,433 61.1,434.1 60,438 58.9,434.1 55,433 58.9,431.9",
										fill: "var(--stele-ink)"
									}),
									/* @__PURE__ */ I("polygon", {
										points: "202,428 203.1,431.9 207,433 203.1,434.1 202,438 200.9,434.1 197,433 200.9,431.9",
										fill: "var(--stele-ink)"
									}),
									/* @__PURE__ */ I("text", {
										x: "131",
										y: "437.5",
										textAnchor: "middle",
										fontFamily: "Sylfaen, Palatino Linotype, Georgia, serif",
										fontSize: "14.5",
										fontWeight: "bold",
										letterSpacing: "2.2",
										fill: "var(--stele-ink)",
										children: "͵ΑΤΠΓ · 1383"
									}),
									/* @__PURE__ */ I("text", {
										x: "131",
										y: "450.5",
										textAnchor: "middle",
										fontFamily: "Cascadia Mono, Consolas, monospace",
										fontSize: "7.8",
										letterSpacing: "1.6",
										fill: "var(--stele-ink-sub)",
										children: "1000 + 300 + 80 + 3"
									}),
									/* @__PURE__ */ I("line", {
										x1: "218",
										y1: "433",
										x2: "252",
										y2: "433",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.6"
									}),
									/* @__PURE__ */ I("path", {
										d: "M243.8 429.2 A8.5 8.5 0 1 0 243.8 436.8",
										fill: "var(--paper-pure)",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.4"
									}),
									/* @__PURE__ */ I("rect", {
										x: "233.2",
										y: "430.2",
										width: "5.6",
										height: "5.6",
										transform: "rotate(45 236 433)",
										fill: "var(--axis-ink)"
									}),
									/* @__PURE__ */ I("rect", {
										x: "247",
										y: "424",
										width: "5",
										height: "18",
										fill: "var(--stele-bg)",
										stroke: "var(--axis-ink)",
										strokeWidth: "1.2"
									}),
									/* @__PURE__ */ I("line", {
										x1: "56",
										y1: "474",
										x2: "206",
										y2: "474",
										stroke: "var(--rule-mid)",
										strokeWidth: "0.9"
									}),
									/* @__PURE__ */ I("line", {
										x1: "88",
										y1: "478",
										x2: "174",
										y2: "478",
										stroke: "var(--rule-hair)",
										strokeWidth: "0.8"
									})
								] })
							]
						}),
						/* @__PURE__ */ I("div", { className: "a-meridian-axis" }),
						/* @__PURE__ */ I("div", { className: "a-header-step-light" }),
						/* @__PURE__ */ I("div", { className: "a-header-step-mid" }),
						/* @__PURE__ */ I("div", { className: "a-header-hatch" }),
						/* @__PURE__ */ I("div", { className: "a-header-double-rule" }),
						/* @__PURE__ */ I("svg", {
							className: "a-header-caliper-start",
							viewBox: "0 0 32 24",
							fill: "none",
							children: [
								/* @__PURE__ */ I("rect", {
									x: "0",
									y: "3",
									width: "6",
									height: "18",
									fill: "var(--step-deep)",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "6",
									y1: "12",
									x2: "28",
									y2: "12",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.4"
								}),
								/* @__PURE__ */ I("path", {
									d: "M23.5 8.5 A7 7 0 1 0 23.5 15.5",
									fill: "var(--paper-pure)",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.3"
								}),
								/* @__PURE__ */ I("rect", {
									x: "15.5",
									y: "9.5",
									width: "5",
									height: "5",
									transform: "rotate(45 18 12)",
									fill: "var(--axis-ink)"
								})
							]
						}),
						/* @__PURE__ */ I("svg", {
							className: "a-header-caliper-end",
							viewBox: "0 0 32 24",
							fill: "none",
							children: [
								/* @__PURE__ */ I("rect", {
									x: "26",
									y: "3",
									width: "6",
									height: "18",
									fill: "var(--step-deep)",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "4",
									y1: "12",
									x2: "26",
									y2: "12",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.4"
								}),
								/* @__PURE__ */ I("path", {
									d: "M8.5 8.5 A7 7 0 1 1 8.5 15.5",
									fill: "var(--paper-pure)",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.3"
								}),
								/* @__PURE__ */ I("rect", {
									x: "11.5",
									y: "9.5",
									width: "5",
									height: "5",
									transform: "rotate(45 14 12)",
									fill: "var(--axis-ink)"
								})
							]
						}),
						/* @__PURE__ */ I("div", { className: "a-marg-shoulder-light" }),
						/* @__PURE__ */ I("div", { className: "a-marg-shoulder-mid" }),
						/* @__PURE__ */ I("div", { className: "a-marg-shoulder-hatch" }),
						/* @__PURE__ */ I("svg", {
							className: "a-marg-astrolabe-svg",
							viewBox: "1068 62 324 356",
							fill: "none",
							children: [
								/* @__PURE__ */ I("path", {
									d: "M1298 72.6 A240 240 0 0 1 1362 369",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.5"
								}),
								/* @__PURE__ */ I("path", {
									d: "M1303 69.2 A246 246 0 0 1 1367.5 371.5",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.8"
								}),
								/* @__PURE__ */ I("path", {
									d: "M1292 77.5 A232 232 0 0 1 1354.8 365.4",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.85",
									strokeDasharray: "5 4"
								}),
								/* @__PURE__ */ I("rect", {
									x: "1294.5",
									y: "69.5",
									width: "6.5",
									height: "6.5",
									fill: "var(--step-deep)",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.1"
								}),
								/* @__PURE__ */ I("rect", {
									x: "1358.8",
									y: "365.8",
									width: "6.5",
									height: "6.5",
									fill: "var(--step-deep)",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.1"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1318",
									y1: "90.3",
									x2: "1324.5",
									y2: "84.2",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1338.5",
									y1: "114.2",
									x2: "1344",
									y2: "109.8",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1355.8",
									y1: "140",
									x2: "1363.8",
									y2: "135.4",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1369.7",
									y1: "168.1",
									x2: "1376",
									y2: "165.4",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1379.8",
									y1: "197.9",
									x2: "1388.2",
									y2: "195.6",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1385.9",
									y1: "228.7",
									x2: "1392",
									y2: "227.9",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1388",
									y1: "260",
									x2: "1392",
									y2: "260",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.3"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1385.9",
									y1: "291.3",
									x2: "1392",
									y2: "292.1",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1379.8",
									y1: "322.1",
									x2: "1388.2",
									y2: "324.4",
									stroke: "var(--axis-ink)",
									strokeWidth: "1.2"
								}),
								/* @__PURE__ */ I("line", {
									x1: "1370.5",
									y1: "349.8",
									x2: "1377",
									y2: "352.5",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								}),
								/* @__PURE__ */ I("polygon", {
									points: "1336,78 1337.1,81.8 1341,83 1337.1,84.2 1336,88 1334.9,84.2 1331,83 1334.9,81.8",
									fill: "var(--axis-ink)"
								}),
								/* @__PURE__ */ I("polygon", {
									points: "1368,104 1368.9,106.9 1372,108 1368.9,109.1 1368,112 1367.1,109.1 1364,108 1367.1,106.9",
									fill: "var(--rule-strong)"
								}),
								/* @__PURE__ */ I("path", {
									d: "M1350 82 H1356 M1353 79 V85",
									stroke: "var(--rule-mid)",
									strokeWidth: "0.9"
								})
							]
						}),
						/* @__PURE__ */ I("div", { className: "a-marginalia-guide" }),
						/* @__PURE__ */ I("div", { className: "a-right-rail-bg" }),
						/* @__PURE__ */ I("div", { className: "a-dock-step-outer" }),
						/* @__PURE__ */ I("div", { className: "a-dock-step-sub" }),
						/* @__PURE__ */ I("div", { className: "a-dock-step-inner" }),
						/* @__PURE__ */ I("div", { className: "a-dock-hatch-accent" }),
						/* @__PURE__ */ I("div", { className: "a-workbench-bolt-hatch" }),
						/* @__PURE__ */ I("span", { className: "rivet rivet-stele-axis" }),
						/* @__PURE__ */ I("span", { className: "rivet rivet-dock-axis" }),
						/* @__PURE__ */ I("span", { className: "rivet rivet-dock-seal" }),
						/* @__PURE__ */ I("span", { className: "rivet rivet-drawer-left" }),
						/* @__PURE__ */ I("span", { className: "rivet rivet-drawer-right" })
					]
				}),
				/* @__PURE__ */ I("aside", {
					className: "st-stele-shell",
					"aria-label": "路标台主碑导航",
					children: [/* @__PURE__ */ I("div", {
						className: "stele-masthead",
						children: [/* @__PURE__ */ I("div", {
							className: "stele-brand-group",
							children: [/* @__PURE__ */ I("button", {
								type: "button",
								className: "stele-brand",
								disabled: a.sidebarImporting,
								onClick: a.onGoLibrary,
								children: "路标台"
							}), /* @__PURE__ */ I("button", {
								type: "button",
								className: "stele-ward-micro",
								onClick: () => a.onOpenWardGate?.(),
								"aria-label": "查看路标台扉页",
								children: "͵ΑΤΠΓ"
							})]
						}), /* @__PURE__ */ I("button", {
							type: "button",
							className: "stele-back",
							disabled: a.sidebarImporting,
							onClick: a.onGoLibrary,
							children: "◂ 回手札库"
						})]
					}), /* @__PURE__ */ I("nav", {
						className: "stele-nav",
						"aria-label": "全局主导航",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "stele-nav-item",
								onClick: a.onGoJournal,
								children: [/* @__PURE__ */ I("span", {
									className: "nav-idx",
									children: "01"
								}), "当前手札"]
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: `stele-nav-item${a.activeModal === "reference" ? " is-active" : ""}`,
								onClick: a.onOpenReference,
								children: [/* @__PURE__ */ I("span", {
									className: "nav-idx",
									children: "02"
								}), "查阅"]
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: `stele-nav-item${a.activeModal === "tools" ? " is-active" : ""}`,
								onClick: a.onOpenPendingTools,
								children: [/* @__PURE__ */ I("span", {
									className: "nav-idx",
									children: "03"
								}), /* @__PURE__ */ I("span", { children: ["待处理", a.hasPendingTools && /* @__PURE__ */ I("span", {
									className: "stele-pin-dot",
									"aria-hidden": "true"
								})] })]
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: `stele-nav-item${a.activeModal === "creation" ? " is-active" : ""}`,
								onClick: a.onOpenCreation,
								children: [/* @__PURE__ */ I("span", {
									className: "nav-idx",
									children: "04"
								}), "创作"]
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "stele-nav-item is-active",
								"aria-current": "page",
								children: [
									/* @__PURE__ */ I("span", {
										className: "nav-idx",
										children: "05"
									}),
									/* @__PURE__ */ I("span", {
										className: "stele-pin-diamond",
										"aria-hidden": "true"
									}),
									"小剧场"
								]
							})
						]
					})]
				}),
				/* @__PURE__ */ I("footer", {
					className: "st-engine-footer",
					"aria-label": "引擎状态栏",
					children: [/* @__PURE__ */ I("div", {
						className: "a-engine-status",
						children: a.engineFooterText || "引擎状态待同步"
					}), /* @__PURE__ */ I("div", {
						className: "a-engine-actions",
						children: [
							/* @__PURE__ */ I("button", {
								type: "button",
								disabled: a.sidebarImporting,
								onClick: a.onGoLibrary,
								children: "新游戏 / 继续"
							}),
							/* @__PURE__ */ I("span", { children: "·" }),
							/* @__PURE__ */ I("button", {
								type: "button",
								onClick: a.onOpenInfo,
								children: "帮助与日志"
							})
						]
					})]
				}),
				/* @__PURE__ */ I("div", {
					className: "st-edge-tools",
					"aria-label": "全局右侧工具栓",
					children: [
						/* @__PURE__ */ I("button", {
							type: "button",
							className: `a-edge-tool-v${ee ? " is-active" : ""}`,
							"aria-expanded": ee,
							onClick: a.onOpenCompanion,
							children: [/* @__PURE__ */ I("span", {
								className: "edge-companion-pin",
								"aria-hidden": "true"
							}), "同伴的回应"]
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "a-edge-tool-v",
							onClick: () => t(),
							children: "设置"
						}),
						/* @__PURE__ */ I("button", {
							type: "button",
							className: "a-edge-polarity",
							"aria-label": "切换日夜极性",
							title: oe === "nocturne" ? "当前：夜态暗曜 · 点击切换日态羊皮" : "当前：日态羊皮 · 点击切换夜态暗曜",
							onClick: se,
							children: [/* @__PURE__ */ I("span", {
								className: "polarity-glyph",
								"aria-hidden": "true"
							}), /* @__PURE__ */ I("span", { children: "日/夜" })]
						})
					]
				}),
				!c && ie && /* @__PURE__ */ I("div", {
					className: "st-vault-backdrop",
					"aria-hidden": "true",
					onClick: X
				})
			] }),
			/* @__PURE__ */ I("header", {
				className: "st-heading",
				children: [/* @__PURE__ */ I("div", {
					className: "st-heading-title",
					children: [/* @__PURE__ */ I("h1", { children: W?.title || "小剧场" }), /* @__PURE__ */ I("p", { children: W ? /* @__PURE__ */ I(r, { children: [ce(W), /* @__PURE__ */ I("span", {
						className: "st-saved-meta",
						children: ` · ${W.saved_at ? `已保存于 ${W.saved_at}` : "保存状态待核对"}`
					})] }) : "导入资料，选好范围，接着写。" })]
				}), /* @__PURE__ */ I("div", {
					className: "st-heading-controls",
					children: [/* @__PURE__ */ I("div", {
						className: "st-heading-manage",
						children: [
							s && /* @__PURE__ */ I("div", {
								className: "st-vault-head",
								children: [/* @__PURE__ */ I("span", {
									className: "ld-title",
									children: "卷宗 · 查找匣"
								}), /* @__PURE__ */ I("button", {
									type: "button",
									className: "ld-close",
									onClick: X,
									children: "收起 ◂"
								})]
							}),
							/* @__PURE__ */ I("label", {
								className: "st-compact-field",
								children: ["小剧场", /* @__PURE__ */ I("select", {
									value: W?.scope?.theater_id || "",
									onChange: (t) => {
										t.target.value && (h(!1), e.open(t.target.value));
									},
									children: [/* @__PURE__ */ I("option", {
										value: "",
										children: "选择已保存的小剧场"
									}), (o.catalog?.theaters || []).map((e) => /* @__PURE__ */ I("option", {
										value: e.theater_id,
										children: e.title || "未命名小剧场"
									}, e.theater_id))]
								})]
							}),
							W && /* @__PURE__ */ I("label", {
								className: "st-compact-field",
								children: ["分支", /* @__PURE__ */ I("select", {
									value: W.scope.branch_id,
									onChange: (t) => {
										h(!1), e.open(W.scope.theater_id, t.target.value);
									},
									children: (W.branches || []).map((e, t) => /* @__PURE__ */ I("option", {
										value: e.branch_id,
										children: e.title || `分支 ${t + 1}`
									}, e.branch_id))
								})]
							}),
							W && /* @__PURE__ */ I("button", {
								type: "button",
								className: "button small danger",
								disabled: G || (W.branches || []).length <= 1,
								title: (W.branches || []).length <= 1 ? "至少保留一条分支" : "删除当前分支",
								onClick: () => E((e) => !e),
								children: "删除分支"
							}),
							/* @__PURE__ */ I("div", {
								className: "st-new-actions",
								children: [/* @__PURE__ */ I("button", {
									type: "button",
									className: "button small",
									disabled: K,
									onClick: () => {
										_((e) => e === "theater" ? null : "theater"), y(""), x("blank");
									},
									children: "新建小剧场"
								}), W && /* @__PURE__ */ I("button", {
									type: "button",
									className: "button small",
									disabled: K,
									onClick: () => {
										_((e) => e === "branch" ? null : "branch"), y("");
									},
									children: "另存分支"
								})]
							}),
							g && /* @__PURE__ */ I("form", {
								className: "st-new-form",
								onSubmit: ue,
								children: [
									/* @__PURE__ */ I("input", {
										autoFocus: !0,
										"aria-label": g === "theater" ? "新小剧场名字" : "新分支名字",
										value: v,
										onChange: (e) => y(e.target.value),
										placeholder: g === "theater" ? "新小剧场名字" : "新分支名字"
									}),
									g === "theater" && W && /* @__PURE__ */ I("select", {
										"aria-label": "新小剧场起点",
										value: b,
										onChange: (e) => x(e.target.value),
										children: [
											/* @__PURE__ */ I("option", {
												value: "blank",
												children: "空白（重新设置）"
											}),
											/* @__PURE__ */ I("option", {
												value: "settings",
												children: "沿用当前设置（不带正文）"
											}),
											/* @__PURE__ */ I("option", {
												value: "full",
												children: "连正文一起复制"
											})
										]
									}),
									/* @__PURE__ */ I("button", {
										type: "submit",
										className: "button small primary",
										disabled: K,
										children: g === "theater" ? "创建" : "另存"
									}),
									/* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										onClick: () => {
											_(null), y("");
										},
										children: "取消"
									})
								]
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button small",
								onClick: () => {
									h(!1), t();
								},
								children: "模型连接"
							}),
							s && /* @__PURE__ */ I("div", {
								className: "st-vault-search",
								children: [
									/* @__PURE__ */ I("form", {
										className: "linear-input-ruler",
										onSubmit: (t) => {
											t.preventDefault(), e.refresh({
												offset: 0,
												query: D
											}), h(!1);
										},
										children: [
											/* @__PURE__ */ I("span", {
												className: "ruler-k",
												children: "正文查找 ｜"
											}),
											/* @__PURE__ */ I("input", {
												type: "text",
												value: D,
												onChange: (e) => O(e.target.value),
												placeholder: "搜几个字…",
												"aria-label": "正文查找关键词"
											}),
											/* @__PURE__ */ I("button", {
												type: "submit",
												className: "ruler-meta",
												disabled: !W || o.loading,
												children: "查找 ▸"
											})
										]
									}),
									/* @__PURE__ */ I("form", {
										className: "linear-input-ruler",
										onSubmit: (t) => {
											t.preventDefault(), e.refresh({ offset: Math.max(0, Number(k) - 1) }), h(!1);
										},
										children: [
											/* @__PURE__ */ I("span", {
												className: "ruler-k",
												children: "跳至拍号 ｜"
											}),
											/* @__PURE__ */ I("input", {
												type: "number",
												min: "1",
												max: W?.message_total || 1,
												value: k,
												onChange: (e) => A(e.target.value),
												placeholder: "#001",
												"aria-label": "跳转到指定拍号"
											}),
											/* @__PURE__ */ I("button", {
												type: "submit",
												className: "ruler-meta",
												disabled: !W || o.loading || !k,
												children: "定位 ▸"
											})
										]
									}),
									/* @__PURE__ */ I("div", {
										className: "st-vault-links",
										children: [/* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button",
											onClick: () => q("requests"),
											children: "发送记录"
										}), W && /* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button",
											onClick: Y,
											children: "打开章节目录 ▸"
										})]
									})
								]
							})
						]
					}), /* @__PURE__ */ I("div", {
						className: "st-heading-nav",
						children: [
							W && /* @__PURE__ */ I("button", {
								ref: L,
								type: "button",
								className: f ? "button primary" : "button",
								"aria-expanded": f,
								"aria-controls": "st-toc",
								onClick: Y,
								children: "目录"
							}),
							/* @__PURE__ */ I("button", {
								ref: R,
								type: "button",
								className: u.open ? "button primary" : "button",
								"aria-expanded": u.open,
								"aria-controls": "st-drawer",
								onClick: () => u.open ? J() : q(u.page || "director"),
								children: "工作台"
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: `button st-mobile-tools-btn${ie ? " primary" : o.query ? " is-filtered" : ""}`,
								"aria-expanded": ie,
								onClick: X,
								children: ["管理/查找", ae > 0 ? ` · ${ae}` : ""]
							}),
							/* @__PURE__ */ I("button", {
								type: "button",
								className: "button st-compact-polarity-btn",
								"aria-label": "切换日夜极性",
								title: "切换日/夜色温",
								onClick: se,
								children: /* @__PURE__ */ I("span", {
									className: "polarity-glyph",
									"aria-hidden": "true"
								})
							})
						]
					})]
				})]
			}),
			T && W && /* @__PURE__ */ I("div", {
				className: "st-delete-confirm",
				role: "alertdialog",
				"aria-label": "删除分支",
				children: [/* @__PURE__ */ I("p", { children: [
					"删除分支「",
					ce(W),
					"」？这条分支的正文和发送记录会一起删除，不能恢复；其他分支、来源和世界书不动。"
				] }), /* @__PURE__ */ I("div", {
					className: "st-actions",
					children: [/* @__PURE__ */ I("button", {
						type: "button",
						className: "button danger",
						disabled: G,
						onClick: () => {
							E(!1), h(!1), e.deleteBranch();
						},
						children: "确认删除"
					}), /* @__PURE__ */ I("button", {
						type: "button",
						className: "button",
						onClick: () => E(!1),
						children: "取消"
					})]
				})]
			}),
			o.error && /* @__PURE__ */ I("div", {
				className: "st-error",
				role: "alert",
				children: [/* @__PURE__ */ I("p", { children: o.error }), /* @__PURE__ */ I("button", {
					type: "button",
					className: "text-button",
					onClick: () => e.dismissError(),
					children: "收起"
				})]
			}),
			o.notice && /* @__PURE__ */ I("p", {
				className: "st-status",
				role: "status",
				children: o.notice
			}),
			o.catalog?.storage_backup?.ok === !1 && /* @__PURE__ */ I("p", {
				className: "st-warning",
				role: "status",
				children: o.catalog.storage_backup.detail || "当日日备份未完成；游戏存档和上一份成功备份仍保留。"
			}),
			W?.warnings?.length > 0 && /* @__PURE__ */ I("details", {
				className: "st-view-warnings",
				children: [/* @__PURE__ */ I("summary", { children: [
					"材料与连接提醒（",
					W.warnings.length,
					"）"
				] }), W.warnings.map((e, t) => /* @__PURE__ */ I("p", { children: e.detail || e.message || $(e) }, t))]
			}),
			/* @__PURE__ */ I("div", {
				className: "st-body",
				children: [
					W && f && /* @__PURE__ */ I(r, { children: [/* @__PURE__ */ I("div", {
						className: "st-toc-backdrop",
						"aria-hidden": "true",
						onClick: () => p(!1)
					}), /* @__PURE__ */ I(bn, {
						state: o,
						controller: e,
						containerRef: z,
						modal: c && f,
						tabIndex: c && f ? -1 : void 0,
						onCollapse: () => p(!1)
					})] }),
					/* @__PURE__ */ I(_n, {
						state: o,
						controller: e,
						view: W,
						blocked: G,
						inert: ne,
						onOpenDrawer: q,
						onOpenSettings: t,
						onImport: () => e.importFile("chat"),
						onCreate: () => e.create("新小剧场"),
						onCollapseMobileTools: () => h(!1),
						request: n,
						requestAudio: i,
						signpostsCtrl: H
					}),
					W && !c && /* @__PURE__ */ I(Ar, {
						view: W,
						signpostsCtrl: H
					}),
					W && /* @__PURE__ */ I(jr, {
						signpostsCtrl: H,
						onOpenSettings: t
					}),
					u.open && /* @__PURE__ */ I("div", {
						className: "st-drawer-backdrop",
						"aria-hidden": "true",
						onClick: J
					}),
					/* @__PURE__ */ I("aside", {
						id: "st-drawer",
						ref: B,
						className: "st-drawer",
						"aria-label": "右侧工作台",
						role: c && u.open ? "dialog" : void 0,
						"aria-modal": c && u.open ? "true" : void 0,
						tabIndex: c && u.open ? -1 : void 0,
						hidden: !u.open,
						children: [/* @__PURE__ */ I("header", {
							className: "st-drawer-head",
							children: [/* @__PURE__ */ I("nav", {
								className: "st-drawer-tabs",
								role: "tablist",
								"aria-label": "工作台主导航",
								children: Mr.map((e) => {
									let t = le === e.id, n = e.id === "memory" && W?.memory?.pages?.length ? ` · ${W.memory.pages.length}` : e.id === "director" && W?.director_messages?.length ? ` · ${W.director_messages.length}` : "";
									return /* @__PURE__ */ I("button", {
										type: "button",
										role: "tab",
										className: `st-drawer-tab${t ? " is-active" : ""}`,
										"aria-selected": t,
										onClick: () => q(e.id),
										children: [e.label, n]
									}, e.id);
								})
							}), /* @__PURE__ */ I("div", {
								className: "st-drawer-subbar",
								children: [/* @__PURE__ */ I("span", {
									className: "st-drawer-subtitle",
									children: [!Mr.some((e) => e.id === Z) && /* @__PURE__ */ I("button", {
										type: "button",
										className: "text-button",
										onClick: () => q("home"),
										children: "← 返回资料库"
									}), /* @__PURE__ */ I("strong", { children: Nr[Z] || "工作台" })]
								}), /* @__PURE__ */ I("div", {
									className: "st-drawer-secondary",
									children: [
										W && /* @__PURE__ */ I("button", {
											type: "button",
											className: `text-button${Z === "requests" ? " is-active" : ""}`,
											onClick: () => q("requests"),
											children: "发送记录"
										}),
										W && /* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button",
											disabled: !W?.selection?.books?.length,
											onClick: () => w(!0),
											children: "触发调试"
										}),
										/* @__PURE__ */ I("button", {
											type: "button",
											className: `text-button${Z === "st" ? " is-active" : ""}`,
											onClick: () => q("st"),
											children: "酒馆导入"
										}),
										/* @__PURE__ */ I("button", {
											type: "button",
											className: "text-button st-drawer-close",
											onClick: J,
											children: "收起"
										})
									]
								})]
							})]
						}), /* @__PURE__ */ I("div", {
							className: "st-drawer-scroll",
							children: [
								Z === "home" && /* @__PURE__ */ I(Pn, {
									state: o,
									controller: e,
									blocked: G,
									go: q
								}),
								Z === "source" && /* @__PURE__ */ I(Fn, {
									state: o,
									controller: e,
									params: u.params,
									go: q,
									blocked: G
								}),
								Z === "adopt" && /* @__PURE__ */ I(cr, {
									state: o,
									controller: e,
									blocked: G,
									params: u.params,
									go: q
								}),
								Z === "style" && /* @__PURE__ */ I(_r, {
									state: o,
									controller: e,
									blocked: G,
									params: u.params,
									onOpenSettings: t
								}),
								Z === "st" && /* @__PURE__ */ I(Dr, {
									state: o,
									controller: e,
									blocked: G,
									go: q
								}),
								Z === "director" && /* @__PURE__ */ I(Cr, {
									state: o,
									controller: e,
									blocked: G,
									go: q
								}),
								Z === "memory" && /* @__PURE__ */ I(wr, {
									state: o,
									controller: e,
									blocked: G
								}),
								Z === "requests" && /* @__PURE__ */ I(Er, {
									state: o,
									controller: e
								})
							]
						})]
					})
				]
			}),
			C && /* @__PURE__ */ I(kn, {
				state: o,
				controller: e,
				onClose: () => w(!1)
			}),
			o.original && /* @__PURE__ */ I("section", {
				className: "st-original-view",
				"aria-label": "原文件",
				children: [
					/* @__PURE__ */ I("div", {
						className: "st-actions",
						children: [/* @__PURE__ */ I("h2", { children: [
							"原文件 · ",
							o.original.source?.filename,
							" · v",
							o.original.source?.version
						] }), /* @__PURE__ */ I("button", {
							type: "button",
							className: "button",
							autoFocus: !0,
							onClick: () => e.closeOriginal(),
							children: "关闭"
						})]
					}),
					/* @__PURE__ */ I("p", {
						className: "st-note",
						children: [o.original.original?.byte_count ?? "未知", " 字节；这里按纯文本显示，可以选中复制。"]
					}),
					/* @__PURE__ */ I("pre", {
						tabIndex: "0",
						children: $(o.original.text ?? o.original.raw)
					})
				]
			})
		]
	});
}
//#endregion
//#region ../extensions-src/sillytavern/entry.jsx
function zr({ context: e }) {
	let t = j(e);
	return t.current = e, /* @__PURE__ */ I(Rr, {
		controller: O(() => new se({
			catalog: () => t.current.invoke("catalog"),
			chooseFile: (e) => t.current.invoke("chooseFile", e),
			stSources: () => t.current.invoke("stSources"),
			stRoot: () => t.current.invoke("stRoot"),
			operate: (e) => t.current.invoke("operate", e)
		}), []),
		onOpenSettings: e.onOpenSettings,
		request: e.request,
		requestAudio: e.requestAudio
	});
}
//#endregion
export { zr as default };
