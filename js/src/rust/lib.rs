use std::future::Future;
use std::pin::Pin;

use serde::Serialize;
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
extern "C" {
    #[wasm_bindgen(js_namespace = console, js_name = error)]
    fn report_error(error: JsValue);
    /// The DOM primitives the browser supplies so the (DOM-free) core interpreter can run. The
    /// interpreter decides *what* to do; this thin host does the actual DOM poking.
    pub type Host;
    #[wasm_bindgen(method)]
    fn cancelled(this: &Host) -> bool;
    #[wasm_bindgen(catch, method, js_name = whenDefined)]
    fn when_defined(this: &Host, el: &JsValue, prop: Option<&str>) -> Result<JsValue, JsValue>;
    #[wasm_bindgen(method, js_name = reserveCall)]
    fn reserve_call(this: &Host, el: &JsValue) -> CallSlot;
    type CallSlot;
    #[wasm_bindgen(method, getter, js_name = wait)]
    fn call_wait(this: &CallSlot) -> JsValue;
    #[wasm_bindgen(method, getter, js_name = usable)]
    fn call_usable(this: &CallSlot) -> bool;
    #[wasm_bindgen(method)]
    fn release(this: &CallSlot);
    #[wasm_bindgen(method, js_name = copyToClipboard)]
    fn copy_to_clipboard(this: &Host, value: JsValue, result: Option<&str>) -> JsValue;
    #[wasm_bindgen(method, js_name = currentTarget)]
    fn current_target(this: &Host) -> JsValue;
    #[wasm_bindgen(method, js_name = queryId)]
    fn query_id(this: &Host, id: &str) -> JsValue;
    #[wasm_bindgen(catch, method, js_name = getProp)]
    fn get_prop(this: &Host, el: &JsValue, name: &str) -> Result<JsValue, JsValue>;
    #[wasm_bindgen(method, js_name = setProp)]
    fn set_prop(this: &Host, el: &JsValue, name: &str, value: JsValue);
    #[wasm_bindgen(catch, method, js_name = eventValue)]
    fn event_value(this: &Host) -> Result<JsValue, JsValue>;
    #[wasm_bindgen(method, js_name = eventRaw)]
    fn event_raw(this: &Host) -> JsValue;
    #[wasm_bindgen(catch, method, js_name = eventClosest)]
    fn event_closest(this: &Host, selector: &str) -> Result<JsValue, JsValue>;
    #[wasm_bindgen(method, js_name = getField)]
    fn get_field(this: &Host, name: &str) -> JsValue;
    #[wasm_bindgen(method, js_name = getItem)]
    fn get_item(this: &Host, path: &str) -> JsValue;
    #[wasm_bindgen(method, js_name = getScope)]
    fn get_scope(this: &Host, name: &str, path: &str) -> JsValue;
    #[wasm_bindgen(method, js_name = setField)]
    fn set_field(this: &Host, name: &str, value: JsValue);
    #[wasm_bindgen(method)]
    fn emit(this: &Host, event: &str, detail: JsValue, composed: bool);
    #[wasm_bindgen(method, js_name = sendPatch)]
    fn send_patch(this: &Host, model: &str, field: &str, value: JsValue);
    #[wasm_bindgen(method, js_name = callEndpoint)]
    fn call_endpoint(
        this: &Host,
        method: &str,
        url: JsValue,
        body: JsValue,
        result: Option<&str>,
        request: JsValue,
    ) -> JsValue;
    #[wasm_bindgen(method, js_name = refreshTree)]
    fn refresh_tree(this: &Host, url: Option<&str>) -> JsValue;
    #[wasm_bindgen(method, js_name = callNamed)]
    fn call_named(this: &Host, handler: &str);
    #[wasm_bindgen(catch, method, js_name = callMethod)]
    fn call_method(
        this: &Host,
        el: &JsValue,
        method: &str,
        args: JsValue,
    ) -> Result<JsValue, JsValue>;
    #[wasm_bindgen(method, js_name = setStorage)]
    fn set_storage(this: &Host, key: &str, value: JsValue);
    #[wasm_bindgen(method)]
    fn download(this: &Host, filename: JsValue, value: JsValue, content_type: Option<&str>);
}

/// Interpret a serialized action (the core's DSL wire form) against the DOM primitives in `host`.
///
/// Behavior is data: the action is parsed + validated by the shared core, then evaluated here with no
/// `eval`. This is the browser-side half of the action DSL — the same model the Python binding authors.
#[wasm_bindgen]
pub fn interpret(action: &str, host: Host) -> Result<(), JsError> {
    let action = spaday::parse_action(action).map_err(|e| JsError::new(&e))?;
    let mut fut = Box::pin(async move {
        let _ = run(&action, &host).await;
    });
    // Drive synchronously to the first pending await: purely-sync action chains apply inline
    // (same-tick reads keep working); only a chain blocked on a real promise — an `invoke` of
    // an async method, or a step waiting for its element to be defined — continues on the
    // microtask queue, preserving `seq` ordering across it.
    let waker = std::task::Waker::noop();
    let mut cx = std::task::Context::from_waker(waker);
    if fut.as_mut().poll(&mut cx).is_pending() {
        wasm_bindgen_futures::spawn_local(fut);
    }
    Ok(())
}

/// Validate and canonicalize a serialized action with the shared core model.
#[wasm_bindgen]
pub fn normalize_action(value: &str) -> Result<String, JsError> {
    spaday::normalize_action(value).map_err(|error| JsError::new(&error))
}

/// Validate and canonicalize a serialized expression with the shared core model.
#[wasm_bindgen]
pub fn normalize_expr(value: &str) -> Result<String, JsError> {
    spaday::normalize_expr(value).map_err(|error| JsError::new(&error))
}

/// Validate and canonicalize a serialized binding with the shared core model.
#[wasm_bindgen]
pub fn normalize_binding(value: &str) -> Result<String, JsError> {
    spaday::normalize_binding(value).map_err(|error| JsError::new(&error))
}

/// Return JSON Schema for the complete action wire model.
#[wasm_bindgen]
pub fn action_schema() -> Result<String, JsError> {
    spaday::action_schema_json().map_err(|error| JsError::new(&error))
}

/// Return JSON Schema for the complete expression wire model.
#[wasm_bindgen]
pub fn expr_schema() -> Result<String, JsError> {
    spaday::expr_schema_json().map_err(|error| JsError::new(&error))
}

/// Return JSON Schema for the complete binding wire model.
#[wasm_bindgen]
pub fn binding_schema() -> Result<String, JsError> {
    spaday::binding_schema_json().map_err(|error| JsError::new(&error))
}

// Release a reserved invocation even when an argument times out or its action is cancelled.
struct CallTurn(CallSlot);
impl Drop for CallTurn {
    fn drop(&mut self) {
        self.0.release();
    }
}

fn run<'a>(
    action: &'a spaday::Action,
    host: &'a Host,
) -> Pin<Box<dyn Future<Output = Result<(), ()>> + 'a>> {
    Box::pin(run_inner(action, host))
}

async fn run_inner(action: &spaday::Action, host: &Host) -> Result<(), ()> {
    use spaday::Action::{
        CallEndpoint, CopyToClipboard, Download, Emit, If, Invoke, NamedJs, Refresh, SendPatch,
        Sequence, SetField, SetProp, SetStorage, Toggle, ToggleField,
    };
    if host.cancelled() {
        return Err(());
    }
    match action {
        CopyToClipboard { value, result } => {
            let outcome = resolve_thenable(
                host.copy_to_clipboard(eval(value, host).await?, result.as_deref()),
            )
            .await;
            if outcome.as_bool() == Some(false) {
                return Err(());
            }
        }
        SetProp {
            target,
            prop,
            value,
        } => {
            if let Some(el) = resolve(target, host) {
                host.set_prop(&el, prop, eval(value, host).await?);
            }
        }
        Toggle { target, prop } => {
            if let Some(el) = resolve(target, host) {
                if !usable(&el, Some(prop), host).await {
                    return Err(());
                }
                let next = !truthy(&host.get_prop(&el, prop).map_err(report_error)?);
                host.set_prop(&el, prop, JsValue::from_bool(next));
            }
        }
        SetField { field, value } => {
            host.set_field(field, eval(value, host).await?);
        }
        ToggleField { field } => {
            let next = !truthy(&host.get_field(field));
            host.set_field(field, JsValue::from_bool(next));
        }
        Sequence { actions } => {
            for a in actions {
                run(a, host).await?;
            }
        }
        Emit {
            event,
            detail,
            composed,
        } => {
            let d = eval_optional(detail.as_ref(), host).await?;
            host.emit(event, d, *composed);
        }
        SendPatch {
            model,
            field,
            value,
        } => {
            host.send_patch(model, field, eval(value, host).await?);
        }
        If { cond, then, els } => {
            if truthy(&eval(cond, host).await?) {
                return run(then, host).await;
            } else if let Some(e) = els {
                return run(e, host).await;
            }
        }
        CallEndpoint {
            method,
            url,
            body,
            result,
            request,
        } => {
            let u = match url {
                spaday::EndpointUrl::Static(value) => JsValue::from_str(value),
                spaday::EndpointUrl::Expr(expr) => eval(expr, host).await?,
            };
            let b = eval_optional(body.as_ref(), host).await?;
            let options = request
                .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
                .unwrap_or(JsValue::UNDEFINED);
            let done = host.call_endpoint(method, u, b, result.as_deref(), options);
            // await the round-trip so a `seq` continues after the response (and `result`) landed
            let outcome = resolve_thenable(done).await;
            if outcome.as_bool() == Some(false) {
                return Err(());
            }
        }
        Refresh { url } => {
            await_thenable(host.refresh_tree(url.as_deref())).await;
        }
        Invoke {
            target,
            method,
            args,
            result,
        } => {
            if let Some(el) = resolve(target, host) {
                let turn = CallTurn(host.reserve_call(&el));
                let args = eval_args(args, host).await?;
                if !usable(&el, None, host).await {
                    return Err(());
                }
                resolve_thenable(turn.0.call_wait()).await;
                if host.cancelled() || !turn.0.call_usable() {
                    return Err(());
                }
                drop(turn);
                let value = host.call_method(&el, method, args).map_err(report_error)?;
                // await a returned promise so a `seq` continues only after the method settles;
                // rejections were already marked handled (and logged) by the host
                let resolved = resolve_thenable(value).await;
                if host.cancelled() {
                    return Err(());
                }
                if let Some(field) = result {
                    host.set_field(field, resolved);
                }
            }
        }
        SetStorage { key, value } => {
            // resolve a thenable value (e.g. a `call` of an async method) before persisting
            let resolved = resolve_thenable(eval(value, host).await?).await;
            if host.cancelled() {
                return Err(());
            }
            host.set_storage(key, resolved);
        }
        Download {
            filename,
            value,
            content_type,
        } => {
            let resolved = resolve_thenable(eval(value, host).await?).await;
            if host.cancelled() {
                return Err(());
            }
            host.download(
                eval(filename, host).await?,
                resolved,
                content_type.as_deref(),
            );
        }
        NamedJs { handler } => host.call_named(handler),
    }
    Ok(())
}

async fn usable(el: &JsValue, prop: Option<&str>, host: &Host) -> bool {
    let wait = match host.when_defined(el, prop) {
        Ok(wait) => wait,
        Err(error) => {
            report_error(error);
            return false;
        }
    };
    if wait.is_undefined() {
        return true;
    }
    resolve_thenable(wait).await.as_bool() == Some(true) && !host.cancelled()
}

async fn await_thenable(value: JsValue) {
    resolve_thenable(value).await;
}

/// Resolve a thenable to its settled value (undefined on rejection); pass anything else through.
async fn resolve_thenable(value: JsValue) -> JsValue {
    let thenable = value.is_object()
        && js_sys::Reflect::has(&value, &JsValue::from_str("then")).unwrap_or(false);
    if thenable {
        wasm_bindgen_futures::JsFuture::from(js_sys::Promise::resolve(&value))
            .await
            .unwrap_or(JsValue::UNDEFINED)
    } else {
        value
    }
}

async fn eval_args(args: &[spaday::Expr], host: &Host) -> Result<JsValue, ()> {
    let out = js_sys::Array::new();
    for arg in args {
        out.push(&eval(arg, host).await?);
    }
    Ok(out.into())
}

async fn eval_optional(expr: Option<&spaday::Expr>, host: &Host) -> Result<JsValue, ()> {
    match expr {
        Some(expr) => eval(expr, host).await,
        None => Ok(JsValue::UNDEFINED),
    }
}

fn eval<'a>(
    expr: &'a spaday::Expr,
    host: &'a Host,
) -> Pin<Box<dyn Future<Output = Result<JsValue, ()>> + 'a>> {
    Box::pin(eval_inner(expr, host))
}

async fn eval_inner(expr: &spaday::Expr, host: &Host) -> Result<JsValue, ()> {
    use spaday::Expr::{
        Add, All, Any, Arr, Call, Concat, Cond, Eq, Event, EventClosest, EventProp, Field, Item,
        Lit, Not, Obj, Prop, Scope,
    };
    Ok(match expr {
        // json_compatible: JSON objects become plain JS objects (not Maps), so they round-trip through
        // `JSON.stringify` (e.g. a CallEndpoint body) and set cleanly as props.
        Lit { value } => value
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .unwrap_or(JsValue::UNDEFINED),
        Event { path } => {
            let mut value = host.event_value().map_err(report_error)?;
            if let Some(path) = path {
                for key in path.split('.').filter(|part| !part.is_empty()) {
                    if value.is_null() || value.is_undefined() {
                        break;
                    }
                    value = js_sys::Reflect::get(&value, &JsValue::from_str(key))
                        .unwrap_or(JsValue::UNDEFINED);
                }
            }
            value
        }
        EventProp { path } => {
            // Read from the raw DOM event object (e.g. `clientX`, `shiftKey`) — `Event` above
            // walks the smart-default *value* (checked / value / detail) instead.
            let mut value = host.event_raw();
            for key in path.split('.').filter(|part| !part.is_empty()) {
                if value.is_null() || value.is_undefined() {
                    break;
                }
                value = js_sys::Reflect::get(&value, &JsValue::from_str(key))
                    .unwrap_or(JsValue::UNDEFINED);
            }
            value
        }
        EventClosest { selector, path } => {
            // Walk from the closest ancestor of the event target matching `selector` (the host
            // resolves `event.target.closest(selector)`); an empty path is the element itself.
            let mut value = host.event_closest(selector).map_err(report_error)?;
            for key in path.split('.').filter(|part| !part.is_empty()) {
                if value.is_null() || value.is_undefined() {
                    break;
                }
                value = js_sys::Reflect::get(&value, &JsValue::from_str(key))
                    .unwrap_or(JsValue::UNDEFINED);
            }
            value
        }
        Call {
            target,
            method,
            args,
        } => {
            if let Some(el) = resolve(target, host) {
                let args = eval_args(args, host).await?;
                if !usable(&el, None, host).await {
                    return Err(());
                }
                host.call_method(&el, method, args).map_err(report_error)?
            } else {
                JsValue::UNDEFINED
            }
        }
        Field { name } => host.get_field(name),
        Item { path } => host.get_item(path),
        Scope { name, path } => host.get_scope(name, path),
        Not { of } => JsValue::from_bool(!truthy(&eval(of, host).await?)),
        Eq { a, b } => JsValue::from_bool(js_sys::Object::is(
            &eval(a, host).await?,
            &eval(b, host).await?,
        )),
        Add { a, b } => {
            let in_range = |n: &f64| n.abs() <= js_sys::Number::MAX_SAFE_INTEGER;
            let left = eval(a, host).await?.as_f64().filter(in_range);
            let right = eval(b, host).await?.as_f64().filter(in_range);
            match left.zip(right).map(|(a, b)| a + b) {
                Some(sum) if sum == 0.0 => JsValue::from_f64(0.0),
                Some(sum) if in_range(&sum) => JsValue::from_f64(sum),
                _ => JsValue::NULL,
            }
        }
        All { of } => {
            for value in of {
                if !truthy(&eval(value, host).await?) {
                    return Ok(JsValue::FALSE);
                }
            }
            JsValue::TRUE
        }
        Any { of } => {
            for value in of {
                if truthy(&eval(value, host).await?) {
                    return Ok(JsValue::TRUE);
                }
            }
            JsValue::FALSE
        }
        Cond {
            test,
            then,
            otherwise,
        } => {
            if truthy(&eval(test, host).await?) {
                eval(then, host).await?
            } else {
                eval(otherwise, host).await?
            }
        }
        Prop { target, name } => {
            if let Some(el) = resolve(target, host) {
                if !usable(&el, Some(name), host).await {
                    return Err(());
                }
                host.get_prop(&el, name).map_err(report_error)?
            } else {
                JsValue::NULL
            }
        }
        // Compose a plain JS object from each field's evaluated value — e.g. a whole model assembled from
        // live control values for a CallEndpoint body. Plain object => round-trips through JSON.stringify.
        Obj { fields } => {
            let obj = js_sys::Object::new();
            for (name, sub) in fields {
                let _ =
                    js_sys::Reflect::set(&obj, &JsValue::from_str(name), &eval(sub, host).await?);
            }
            obj.into()
        }
        Concat { parts } => {
            let values = js_sys::Array::new();
            for part in parts {
                values.push(&eval(part, host).await?);
            }
            values.join("").into()
        }
        // Compose a plain JS array from each element's evaluated value — the list-building
        // counterpart of Obj (e.g. wrap a dynamic value in a one-element list for a list-typed prop).
        Arr { of } => {
            let values = js_sys::Array::new();
            for element in of {
                values.push(&eval(element, host).await?);
            }
            values.into()
        }
    })
}

fn resolve(target: &spaday::Ref, host: &Host) -> Option<JsValue> {
    use spaday::Ref::{Id, This};
    let el = match target {
        This => host.current_target(),
        Id { id } => host.query_id(id),
    };
    (!el.is_null() && !el.is_undefined()).then_some(el)
}

/// JS truthiness for the values the DSL deals in (bool / number / string / null).
fn truthy(v: &JsValue) -> bool {
    if let Some(b) = v.as_bool() {
        return b;
    }
    if v.is_null() || v.is_undefined() {
        return false;
    }
    if let Some(n) = v.as_f64() {
        return n != 0.0;
    }
    if let Some(s) = v.as_string() {
        return !s.is_empty();
    }
    true
}

/// Diff two JSON-encoded component trees, returning the JSON-encoded patch.
///
/// Thin wrapper over the shared core (`spaday::diff_json`); the same code runs in the PyO3 binding.
#[wasm_bindgen]
pub fn diff(old: &str, new: &str) -> Result<String, JsError> {
    spaday::diff_json(old, new).map_err(|e| JsError::new(&e.to_string()))
}

/// Apply a JSON-encoded patch to a JSON-encoded tree, returning the JSON-encoded result.
#[wasm_bindgen]
pub fn apply(root: &str, patch: &str) -> Result<String, JsError> {
    spaday::apply_json(root, patch).map_err(|e| JsError::new(&e.to_string()))
}

/// Parse a `custom-elements.json` manifest into the JSON-encoded list of component schemas.
#[wasm_bindgen]
pub fn parse_cem(manifest: &str) -> Result<String, JsError> {
    spaday::parse_cem(manifest).map_err(|e| JsError::new(&e.to_string()))
}

/// Frame a JSON-encoded tree/patch into transports' length-prefixed envelope bytes.
///
/// `kind` is `"snapshot"` or `"patch"`; `codec` is `"application/json"` or `"application/msgpack"`.
/// `rev` is a `u32` (not `u64`) so JS passes a plain number rather than a BigInt.
#[wasm_bindgen]
pub fn encode_frame(
    payload: &str,
    model_type: &str,
    kind: &str,
    rev: u32,
    codec: &str,
) -> Result<Vec<u8>, JsError> {
    spaday::encode_frame(payload, model_type, kind, rev as u64, codec).map_err(|e| JsError::new(&e))
}

/// Decode one frame back to a `{"model_type","kind","rev","payload"}` JSON string.
#[wasm_bindgen]
pub fn decode_frame(frame: &[u8]) -> Result<String, JsError> {
    spaday::decode_frame(frame).map_err(|e| JsError::new(&e))
}

#[wasm_bindgen]
pub fn normalize_effect(value: &str) -> Result<String, JsError> {
    spaday::normalize_effect(value).map_err(|error| JsError::new(&error))
}

#[wasm_bindgen]
pub fn normalize_readiness(value: &str) -> Result<String, JsError> {
    spaday::normalize_readiness(value).map_err(|error| JsError::new(&error))
}
