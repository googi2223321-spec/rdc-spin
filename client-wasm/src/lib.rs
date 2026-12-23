use js_sys::{Array, Function, Object, Reflect};
use serde::Deserialize;
use wasm_bindgen::{closure::Closure, prelude::*, JsCast};
use wasm_bindgen_futures::{spawn_local, JsFuture};
use web_sys::{
    Document, Element, Event, FormData, HtmlButtonElement, HtmlElement, HtmlFormElement,
    HtmlInputElement, Request, RequestInit, Response, UrlSearchParams, Window,
};

fn window() -> Option<Window> { web_sys::window() }
fn document() -> Option<Document> { window()?.document() }
fn q(selector: &str) -> Option<Element> { document()?.query_selector(selector).ok().flatten() }
fn qs(selector: &str) -> Vec<Element> {
    let list = document().and_then(|d| d.query_selector_all(selector).ok());
    let Some(list) = list else { return vec![] };
    (0..list.length()).filter_map(|i| list.item(i)).filter_map(|n| n.dyn_into::<Element>().ok()).collect()
}
fn text(el: &Element, value: &str) { el.set_text_content(Some(value)); }
fn html(el: &Element) -> Option<HtmlElement> { el.clone().dyn_into::<HtmlElement>().ok() }
fn input(el: &Element) -> Option<HtmlInputElement> { el.clone().dyn_into::<HtmlInputElement>().ok() }
fn call(obj: &JsValue, name: &str, args: &[JsValue]) -> Result<JsValue, JsValue> {
    let f = Reflect::get(obj, &JsValue::from_str(name))?.dyn_into::<Function>()?;
    let a = Array::new();
    for arg in args { a.push(arg); }
    f.apply(obj, &a)
}
fn reduced_motion() -> bool {
    window().and_then(|w| w.match_media("(prefers-reduced-motion: reduce)").ok().flatten())
        .map(|m| m.matches()).unwrap_or(false)
}
fn number_ru(v: i64) -> String {
    let raw = v.to_string();
    let mut out = String::new();
    for (i, c) in raw.chars().enumerate() {
        if i > 0 && (raw.len() - i) % 3 == 0 { out.push('\u{a0}'); }
        out.push(c);
    }
    out
}
fn animate(el: &Element, frames: JsValue, options: JsValue) {
    let _ = call(el.as_ref(), "animate", &[frames, options]);
}
fn object(pairs: &[(&str, JsValue)]) -> JsValue {
    let o = Object::new();
    for (k,v) in pairs { let _ = Reflect::set(&o, &JsValue::from_str(k), v); }
    o.into()
}
fn set_style(el: &Element, name: &str, value: &str) {
    if let Some(h) = html(el) { let _ = h.style().set_property(name, value); }
}
fn append_to(parent: &Element, child: &Element) { let _ = parent.append_child(child); }

fn snow() {
    if reduced_motion() { return; }
    let Some(layer) = q("#snow") else { return };
    let width = window().and_then(|w| w.inner_width().ok()).and_then(|v| v.as_f64()).unwrap_or(1000.0);
    let count = if width < 700.0 { 18 } else { 30 };
    for _ in 0..count {
        if let Some(flake) = document().and_then(|d| d.create_element("i").ok()) {
            let rnd = |n: f64| js_sys::Math::random() * n;
            set_style(&flake, "--x", &format!("{}%", rnd(100.0)));
            set_style(&flake, "--d", &format!("{}s", 14.0 + rnd(18.0)));
            set_style(&flake, "--delay", &format!("-{}s", rnd(28.0)));
            set_style(&flake, "--s", &format!("{}px", 1.5 + rnd(3.5)));
            set_style(&flake, "--drift", &format!("{}px", rnd(100.0)-50.0));
            set_style(&flake, "--o", &format!("{:.2}", 0.18 + rnd(0.5)));
            append_to(&layer, &flake);
        }
    }
}
fn burst(el: &Element) {
    if reduced_motion() { return; }
    let Ok(rect) = call(el.as_ref(), "getBoundingClientRect", &[]) else { return };
    let get = |k: &str| Reflect::get(&rect, &JsValue::from_str(k)).ok().and_then(|v| v.as_f64()).unwrap_or(0.0);
    for i in 0..36 {
        let Some(s) = document().and_then(|d| d.create_element("i").ok()) else { continue };
        s.set_attribute("class","spark").ok();
        set_style(&s, "left", &format!("{}px", get("left")+get("width")/2.0));
        set_style(&s, "top", &format!("{}px", get("top")+get("height")/2.0));
        set_style(&s, "background", &format!("hsl({},95%,62%)", i*37));
        if let Some(body) = document().and_then(|d| d.body()) { let _ = body.append_child(&s); }
        let a = js_sys::Math::random()*6.28;
        let d = 60.0+js_sys::Math::random()*150.0;
        let frames = Array::new();
        frames.push(&object(&[("transform",JsValue::from_str("none")),("opacity",JsValue::from_f64(1.0))]));
        frames.push(&object(&[
            ("transform",JsValue::from_str(&format!("translate({}px,{}px) rotate({}deg)",a.cos()*d,a.sin()*d+90.0,d*5.0))),
            ("opacity",JsValue::from_f64(0.0))
        ]));
        let opts = object(&[("duration",JsValue::from_f64(900.0+js_sys::Math::random()*500.0)),
            ("easing",JsValue::from_str("cubic-bezier(.15,.6,.4,1)"))]);
        animate(&s, frames.into(), opts);
        let s2=s.clone();
        let cb=Closure::<dyn FnMut()>::once(move || { s2.remove(); });
        if let Some(w)=window() {
            let _=w.set_timeout_with_callback_and_timeout_and_arguments_0(cb.as_ref().unchecked_ref(),1400);
        }
        cb.forget();
    }
}
fn pop(el: &Element) {
    let frames=Array::new();
    frames.push(&object(&[("transform",JsValue::from_str("scale(.6)")),("opacity",JsValue::from_f64(0.0))]));
    frames.push(&object(&[("transform",JsValue::from_str("scale(1.12)")),("opacity",JsValue::from_f64(1.0))]));
    frames.push(&object(&[("transform",JsValue::from_str("none"))]));
    animate(el,frames.into(),object(&[("duration",JsValue::from_f64(350.0))]));
}
fn balance(v: i64) {
    use std::{cell::RefCell, rc::Rc};
    let Some(el)=q("[data-balance]") else{return};
    let from=el.text_content().unwrap_or_default().chars().filter(|c|c.is_ascii_digit()).collect::<String>().parse::<i64>().unwrap_or(0);
    let start=js_sys::Date::now();
    let target=el.clone();
    let callback: Rc<RefCell<Option<Closure<dyn FnMut(f64)>>>>=Rc::new(RefCell::new(None));
    let callback2=callback.clone();
    *callback.borrow_mut()=Some(Closure::wrap(Box::new(move |now:f64| {
        let k=((now-start)/600.0).clamp(0.0,1.0);
        text(&target,&number_ru((from as f64+(v-from) as f64*k).round() as i64));
        if k<1.0 {
            if let Some(w)=window() {
                if let Some(cb)=callback2.borrow().as_ref() {
                    let _=w.request_animation_frame(cb.as_ref().unchecked_ref());
                }
            }
        } else if let Some(w)=window() {
            let cleanup_ref=callback2.clone();
            let cleanup=Closure::<dyn FnMut()>::once(move || { cleanup_ref.borrow_mut().take(); });
            let _=w.set_timeout_with_callback_and_timeout_and_arguments_0(cleanup.as_ref().unchecked_ref(),0);
            cleanup.forget();
        }
    }) as Box<dyn FnMut(f64)>));
    if let Some(w)=window() {
        if let Some(cb)=callback.borrow().as_ref(){let _=w.request_animation_frame(cb.as_ref().unchecked_ref());}
    }
}
#[derive(Deserialize)]
struct ApiResult {
    #[serde(default)] ok: bool,
    #[serde(default)] message: String,
    #[serde(default)] online: i64,
    #[serde(default)] balance: i64,
    #[serde(default)] seq: Option<i64>,
    #[serde(default)] index: usize,
    #[serde(default)] id: i64,
    #[serde(default)] side: String,
}
async fn api(url: &str, data: Option<UrlSearchParams>) -> Result<ApiResult,String> {
    let mut init=RequestInit::new();
    init.set_method(if data.is_some(){"POST"}else{"GET"});
    init.set_cache(web_sys::RequestCache::NoStore);
    if let Some(body)=data { init.set_body(body.as_ref()); }
    let req=Request::new_with_str_and_init(url,&init).map_err(|_|"Не удалось отправить запрос".to_string())?;
    if let Some(w)=window() {
        let value=JsFuture::from(w.fetch_with_request(&req)).await.map_err(|_|"Ошибка сети. Попробуй ещё раз.".to_string())?;
        let resp:Response=value.dyn_into().map_err(|_|"Некорректный ответ сервера".to_string())?;
        let json=JsFuture::from(resp.json().map_err(|_|"Обнови страницу и попробуй снова".to_string())?).await
            .map_err(|_|"Некорректный ответ сервера".to_string())?;
        let d:ApiResult=serde_wasm_bindgen::from_value(json).map_err(|_|"Некорректный ответ сервера".to_string())?;
        if !resp.ok() || !d.ok { return Err(if d.message.is_empty(){"Ошибка запроса".into()}else{d.message}); }
        return Ok(d);
    }
    Err("Браузер недоступен".into())
}
fn csrf() -> String {
    q("meta[name=csrf]").and_then(|e|e.get_attribute("content")).unwrap_or_default()
}
fn form_data(form: &HtmlFormElement) -> Result<UrlSearchParams,String> {
    let fd=FormData::new_with_form(form).map_err(|_|"Не удалось прочитать форму".to_string())?;
    let params=UrlSearchParams::new().map_err(|_|"Не удалось подготовить запрос".to_string())?;
    let entries=call(fd.as_ref(),"entries",&[]).map_err(|_|"Ошибка формы".to_string())?;
    let iter=js_sys::try_iter(&entries).map_err(|_|"Ошибка формы".to_string())?.ok_or("Ошибка формы")?;
    for item in iter {
        let pair=item.map_err(|_|"Ошибка формы".to_string())?;
        let arr=Array::from(&pair);
        let key=arr.get(0).as_string().unwrap_or_default();
        let value=arr.get(1).as_string().unwrap_or_default();
        call(params.as_ref(), "append", &[JsValue::from_str(&key), JsValue::from_str(&value)])
            .map_err(|_| "Не удалось подготовить данные формы".to_string())?;
    }
    call(params.as_ref(), "append", &[JsValue::from_str("_csrf"), JsValue::from_str(&csrf())])
        .map_err(|_| "Не удалось добавить CSRF-токен".to_string())?;
    Ok(params)
}
fn setup_chips() {
    for box_el in qs(".chips") {
        let Some(form)=box_el.closest("form").ok().flatten().and_then(|e|e.dyn_into::<HtmlFormElement>().ok()) else {continue};
        for amount in [10,100,500,1000] {
            let Some(b)=document().and_then(|d|d.create_element("button").ok()) else {continue};
            b.set_attribute("type","button").ok();
            text(&b,&amount.to_string());
            let form2=form.clone(); let box2=box_el.clone(); let b2=b.clone();
            let cb=Closure::<dyn FnMut(Event)>::new(move |_event: Event| {
                if let Ok(Some(stake))=form2.query_selector("[name=stake]") {
                    if let Some(i)=input(&stake){i.set_value(&amount.to_string());}
                }
                for x in box2.query_selector_all("button").ok().into_iter().flat_map(|l|(0..l.length()).filter_map(move |i|l.item(i))) {
                    if let Ok(e)=x.dyn_into::<Element>() {let _=e.class_list().remove_1("is-active");}
                }
                let _=b2.class_list().add_1("is-active");
            });
            b.add_event_listener_with_callback("click",cb.as_ref().unchecked_ref()).ok(); cb.forget();
            append_to(&box_el,&b);
        }
    }
}
fn setup_confirm() {
    let cb=Closure::<dyn FnMut(Event)>::new(move |e: Event| {
        let target=e.target();
        let Some(t)=target.and_then(|v|v.dyn_into::<Element>().ok()) else{return};
        let submitter=e.clone().dyn_into::<web_sys::SubmitEvent>().ok()
            .and_then(|se|se.submitter()).and_then(|n|n.dyn_into::<Element>().ok())
            .and_then(|el|el.get_attribute("data-confirm"));
        let confirm=submitter.or_else(||t.get_attribute("data-confirm"))
            .or_else(||t.closest("form").ok().flatten().and_then(|f|f.get_attribute("data-confirm")));
        if let Some(message)=confirm {
            let accepted=window().and_then(|w|w.confirm_with_message(&message).ok()).unwrap_or(false);
            if !accepted {e.prevent_default();}
        }
    });
    if let Some(d)=document(){d.add_event_listener_with_callback("submit",cb.as_ref().unchecked_ref()).ok();}
    cb.forget();
}
fn setup_table_labels() {
    for table in qs(".adm table") {
        let headers=table.query_selector_all("th").ok();
        let labels:Vec<String>=headers.map(|h|(0..h.length()).filter_map(|i|h.item(i)).filter_map(|n|n.text_content()).collect()).unwrap_or_default();
        if let Ok(rows)=table.query_selector_all("tbody tr") {
            for i in 0..rows.length() {
                if let Some(row)=rows.item(i).and_then(|n|n.dyn_into::<Element>().ok()) {
                    if let Ok(cells)=row.query_selector_all("td") {
                        for j in 0..cells.length() {
                            if let Some(cell)=cells.item(j).and_then(|n|n.dyn_into::<Element>().ok()) {
                                if let Some(label)=labels.get(j as usize){cell.set_attribute("data-label",label).ok();}
                            }
                        }
                    }
                }
            }
        }
    }
}
fn online_ping() {
    let cb=Closure::<dyn FnMut()>::new(move || {
        if document().map(|d|d.hidden()).unwrap_or(true){return}
        spawn_local(async {
            if let Ok(d)=api("/online-ping",None).await {
                if let Some(el)=q("#online-count"){text(&el,&d.online.to_string());}
            }
        });
    });
    if let Some(w)=window(){let _=w.set_interval_with_callback_and_timeout_and_arguments_0(cb.as_ref().unchecked_ref(),60_000);}
    cb.forget();
}
fn setup_fast() {
    let Some(fast)=q("#fast").and_then(|e|input(&e)) else{return};
    if let Some(w)=window() {
        if let Ok(Some(storage))=w.local_storage(){
            fast.set_checked(storage.get_item("fast").ok().flatten().as_deref()==Some("1"));
            let cb=Closure::<dyn FnMut(Event)>::new(move |e: Event| {
                if let Some(i)=e.target().and_then(|x|x.dyn_into::<HtmlInputElement>().ok()) {
                    if let Some(w)=window(){if let Ok(Some(s))=w.local_storage(){let _=s.set_item("fast",if i.checked(){"1"}else{"0"});}}
                }
            });
            fast.add_event_listener_with_callback("change",cb.as_ref().unchecked_ref()).ok();cb.forget();
        }
    }
}
fn spin_form() {
    use std::{cell::Cell, rc::Rc};
    let Some(form)=q("form[data-game]").and_then(|e|e.dyn_into::<HtmlFormElement>().ok()) else{return};
    let fast=q("#fast").and_then(|e|input(&e));
    let angle=Rc::new(Cell::new(0.0f64));
    let form_for_submit = form.clone();
    let cb=Closure::<dyn FnMut(Event)>::new(move |e: Event| {
        e.prevent_default();
        let form=form_for_submit.clone();
        let fast_state=fast.clone();
        let angle_state=angle.clone();
        let url=form.get_attribute("data-game").unwrap_or_else(||"/spin".into());
        spawn_local(async move {
            let btn=form.query_selector(".wide").ok().flatten().and_then(|e|e.dyn_into::<HtmlButtonElement>().ok());
            let out=q("#result");
            if let Some(b)=&btn {b.set_disabled(true);}
            if let Some(o)=&out{text(o,"…");}
            let result=form_data(&form).and_then(|d| Ok(d));
            let response=match result {Ok(d)=>api(&url,Some(d)).await,Err(e)=>Err(e)};
            match response {
                Err(err)=>{if let Some(o)=out{text(&o,&err);}if let Some(b)=btn{b.set_disabled(false);}}
                Ok(d)=>{
                    if let Some(seq)=d.seq {
                        if let Ok(Some(el))=form.query_selector("input[name=seq]"){if let Some(i)=input(&el){i.set_value(&seq.to_string());}}
                    }
                    let wheel=q("#wheel");
                    let mut ms=900.0;
                    if let Some(w)=wheel {
                        let ids=w.get_attribute("data-ids").unwrap_or_default();
                        let ids:Vec<&str>=ids.split(',').collect();
                        let expected_id=d.id.to_string();
                        if ids.get(d.index).copied()!=Some(expected_id.as_str()) {
                            balance(d.balance);
                            if let Some(win)=window(){let _=win.alert_with_message("Колесо изменилось, обновляю страницу.");let _=win.location().reload();}
                            return;
                        }
                        let n=w.get_attribute("data-n").and_then(|x|x.parse::<f64>().ok()).unwrap_or(1.0).max(1.0);
                        ms=if fast_state.as_ref().map(|x|x.checked()).unwrap_or(false){1200.0}else{3500.0};
                        let to=360.0-(d.index as f64+0.5)*360.0/n;
                        let previous=angle_state.get();
                        let next=previous-previous%360.0+360.0*5.0+to;
                        angle_state.set(next);
                        let frames=Array::new();
                        frames.push(&object(&[("transform",JsValue::from_str(&format!("rotate({previous}deg)")))]));
                        frames.push(&object(&[("transform",JsValue::from_str(&format!("rotate({next}deg)")))]));
                        animate(&w,frames.into(),object(&[("duration",JsValue::from_f64(ms)),("easing",JsValue::from_str("cubic-bezier(.1,.7,.1,1)")),("fill",JsValue::from_str("forwards"))]));
                    }
                    // Preserve the legacy coin behavior: start the flip immediately,
                    // then settle on the server-provided side after the animation.
                    if q("#wheel").is_none() {
                        if let Some(coin)=q("#coin") {
                            let _=coin.set_attribute("class", "coin huge flip");
                        }
                    }
                    let out2=out.clone(); let btn2=btn.clone(); let balance_after=d.balance; let d2=d;
                    let done=Closure::<dyn FnMut()>::once(move || {
                        if let Some(o)=out2 {
                            text(&o,&d2.message); pop(&o);
                            if let Some(c)=q("#coin"){c.set_attribute("class",if d2.side=="green"{"coin huge green"}else{"coin huge flip"}).ok();}
                            let win=d2.message.starts_with("Победа") || d2.message.split(':').next().map(|x|x.trim().trim_start_matches('x').parse::<f64>().unwrap_or(0.0)>1.0).unwrap_or(false);
                            if let Some(cl)=html(&o){if win{let _=cl.class_list().add_1("good");}else{let _=cl.class_list().remove_1("good");}}
                            if win{burst(&o);}
                        }
                        balance(balance_after);
                        if let Some(b)=btn2{b.set_disabled(false);}
                    });
                    if let Some(w)=window(){let _=w.set_timeout_with_callback_and_timeout_and_arguments_0(done.as_ref().unchecked_ref(),ms as i32);}
                    done.forget();
                }
            }
        });
    });
    form.add_event_listener_with_callback("submit",cb.as_ref().unchecked_ref()).ok();cb.forget();
}
fn telegram_init() {
    let Some(w)=window() else{return};
    let tg=Reflect::get(w.as_ref(),&JsValue::from_str("Telegram")).ok().and_then(|v|Reflect::get(&v,&JsValue::from_str("WebApp")).ok());
    let Some(tg)=tg else{return};
    if tg.is_null() || tg.is_undefined() { return; }
    if let Some(d)=document(){let _=d.document_element().map(|e|e.class_list().add_1("tg-miniapp"));}
    let platform=Reflect::get(&tg,&JsValue::from_str("platform")).ok().and_then(|v|v.as_string()).unwrap_or_default().to_lowercase();
    let class=if ["tdesktop","macos","windows","linux"].iter().any(|x|platform.contains(x)){"tg-desktop"}else{"tg-mobile"};
    if let Some(d)=document(){let _=d.document_element().map(|e|e.class_list().add_1(class));}
    let tg_for_sync=tg.clone();
    let sync=Closure::<dyn FnMut()>::new(move || {
        let h=Reflect::get(&tg_for_sync,&JsValue::from_str("viewportStableHeight")).ok().and_then(|v|v.as_f64())
            .or_else(||Reflect::get(&tg_for_sync,&JsValue::from_str("viewportHeight")).ok().and_then(|v|v.as_f64()))
            .or_else(||window().and_then(|w|w.inner_height().ok()).and_then(|v|v.as_f64()));
        if let Some(height)=h {if let Some(d)=document(){if let Some(el)=d.document_element().and_then(|e|e.dyn_into::<HtmlElement>().ok()){let _=el.style().set_property("--tg-viewport-height",&format!("{height}px"));}}}
    });
    let _=call(&tg,"ready",&[]);let _=call(&tg,"setHeaderColor",&[JsValue::from_str("#050916")]);
    let _=call(&tg,"setBackgroundColor",&[JsValue::from_str("#050916")]);let _=call(&tg,"expand",&[]);
    let _=sync.as_ref().unchecked_ref::<Function>().call0(&JsValue::NULL);
    let _=call(&tg,"onEvent",&[JsValue::from_str("viewportChanged"),sync.as_ref().clone()]);
    let _=call(&tg,"onEvent",&[JsValue::from_str("fullscreenChanged"),sync.as_ref().clone()]);
    sync.forget();
}

#[wasm_bindgen(start)]
pub fn start() {
    console_error_panic_hook::set_once();
    snow();setup_confirm();setup_table_labels();telegram_init();
    if q("body").and_then(|b|b.get_attribute("data-me")).is_some() {
        online_ping();setup_chips();setup_fast();spin_form();
    }
}
