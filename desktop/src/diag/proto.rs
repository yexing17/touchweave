//! Diagnostics request/response envelopes and strict command validation.

use super::{
    json::{self, obj, string, Json},
    valid_max_size, validate_session_name, CmdError, REQUEST_SCHEMA, SCHEMA,
};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ErrorInfo {
    pub code: String,
    pub message: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Response {
    pub ok: bool,
    pub command: String,
    pub session: String,
    pub data: Json,
    pub error: Option<ErrorInfo>,
}

impl Response {
    pub fn success(command: &str, session: &str, data: Json) -> Self {
        Self {
            ok: true,
            command: command.to_owned(),
            session: session.to_owned(),
            data,
            error: None,
        }
    }
    pub fn failure(command: &str, session: &str, error: &CmdError) -> Self {
        Self {
            ok: false,
            command: command.to_owned(),
            session: session.to_owned(),
            data: Json::Null,
            error: Some(ErrorInfo {
                code: error.code.to_owned(),
                message: error.message.clone(),
            }),
        }
    }
    pub fn to_json(&self) -> Json {
        obj(vec![
            ("schema", string(SCHEMA)),
            ("ok", Json::Bool(self.ok)),
            ("command", string(&self.command)),
            ("session", string(&self.session)),
            ("data", self.data.clone()),
            (
                "error",
                match &self.error {
                    Some(e) => obj(vec![
                        ("code", string(&e.code)),
                        ("message", string(&e.message)),
                    ]),
                    None => Json::Null,
                },
            ),
        ])
    }
    pub fn to_line(&self) -> String {
        let mut line = self.to_json().to_json_string();
        line.push('\n');
        line
    }
    pub fn parse(text: &str) -> Result<Self, String> {
        let value = json::parse(text)?;
        if value.get_str("schema") != Some(SCHEMA) {
            return Err("unexpected response schema".into());
        }
        let ok = value.get_bool("ok").ok_or("missing ok")?;
        let command = value
            .get_str("command")
            .ok_or("missing command")?
            .to_owned();
        let session = value
            .get_str("session")
            .ok_or("missing session")?
            .to_owned();
        let data = value.get("data").cloned().unwrap_or(Json::Null);
        let error = match value.get("error") {
            Some(Json::Null) | None => None,
            Some(Json::Obj(_)) => {
                let e = value.get("error").unwrap();
                Some(ErrorInfo {
                    code: e.get_str("code").ok_or("missing error.code")?.to_owned(),
                    message: e
                        .get_str("message")
                        .ok_or("missing error.message")?
                        .to_owned(),
                })
            }
            Some(_) => return Err("invalid error field".into()),
        };
        if ok && error.is_some() {
            return Err("ok response carries an error".into());
        }
        if !ok && error.is_none() {
            return Err("failure response lacks an error".into());
        }
        Ok(Self {
            ok,
            command,
            session,
            data,
            error,
        })
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Request {
    pub id: String,
    pub session: String,
    pub command: String,
    pub args: Vec<String>,
    pub expires_at_ms: u64,
}

pub(crate) fn valid_request_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 96
        && id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

impl Request {
    pub(crate) fn encode(&self) -> String {
        obj(vec![
            ("schema", string(REQUEST_SCHEMA)),
            ("id", string(&self.id)),
            ("session", string(&self.session)),
            ("command", string(&self.command)),
            (
                "args",
                Json::Arr(self.args.iter().map(|a| Json::Str(a.clone())).collect()),
            ),
            ("expires_at_ms", Json::UInt(self.expires_at_ms)),
        ])
        .to_json_string()
    }
    pub(crate) fn parse(text: &str) -> Result<Self, String> {
        let value = json::parse(text)?;
        if value.get_str("schema") != Some(REQUEST_SCHEMA) {
            return Err("unexpected request schema".into());
        }
        let id = value.get_str("id").ok_or("missing id")?.to_owned();
        if !valid_request_id(&id) {
            return Err("invalid id".into());
        }
        let session = value
            .get_str("session")
            .ok_or("missing session")?
            .to_owned();
        validate_session_name(&session).map_err(str::to_owned)?;
        let command = value
            .get_str("command")
            .ok_or("missing command")?
            .to_owned();
        let args = value
            .get("args")
            .and_then(Json::as_arr)
            .ok_or("missing args")?
            .iter()
            .map(|a| a.as_str().map(str::to_owned).ok_or("invalid arg"))
            .collect::<Result<Vec<_>, _>>()?;
        let expires_at_ms = value
            .get("expires_at_ms")
            .and_then(Json::as_u64)
            .ok_or("missing expires_at_ms")?;
        Ok(Self {
            id,
            session,
            command,
            args,
            expires_at_ms,
        })
    }
}

const NO_ARG_COMMANDS: &[&str] = &[
    "devices",
    "status",
    "metrics",
    "stop",
    "back",
    "capture",
    "trace-start",
    "trace-stop",
    "close",
];

pub(crate) fn valid_target(target: &str) -> bool {
    !target.is_empty()
        && target.len() <= 64
        && target
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

pub(crate) fn validate_command_args(command: &str, args: &[String]) -> Result<(), CmdError> {
    if NO_ARG_COMMANDS.contains(&command) {
        if args.is_empty() {
            return Ok(());
        }
        return Err(CmdError::new(
            "bad_arguments",
            format!("{command} takes no arguments"),
        ));
    }
    if command == "select" {
        let valid = match args {
            [target] => valid_target(target),
            [target, flag, value] => {
                valid_target(target) && flag == "--max-size" && valid_max_size(value)
            }
            _ => false,
        };
        if !valid {
            return Err(CmdError::new(
                "bad_arguments",
                "select requires <transport-id> [--max-size 0|1600]",
            ));
        }
        return Ok(());
    }
    Err(CmdError::new("unknown_command", "unknown command"))
}
