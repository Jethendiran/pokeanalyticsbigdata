use axum::{
    Json, Router,
    extract::{Path, Query, State, rejection::QueryRejection},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::get,
};
use firestore::{FirestoreDb, FirestoreDocument, FirestoreJsonEncoding, FirestoreJsonOptions};
use serde::Deserialize;
use serde_json::{Value, json};
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::sync::OnceCell;

#[path = "../firestore_connection.rs"]
mod firestore_connection;

const PROJECT_NAME: &str = "PokéAnalytics";
const VERSION: &str = "1.0.0";

#[derive(Clone, Default)]
struct AppState {
    db: Arc<OnceCell<FirestoreDb>>,
}

impl AppState {
    async fn firestore(&self) -> Result<&FirestoreDb, ApiError> {
        self.db
            .get_or_try_init(firestore_connection::create_firestore_client)
            .await
            .map_err(|error| ApiError::new(StatusCode::SERVICE_UNAVAILABLE, error.to_string()))
    }
}

struct ApiError {
    status: StatusCode,
    detail: String,
}

impl ApiError {
    fn new(status: StatusCode, detail: impl Into<String>) -> Self {
        Self {
            status,
            detail: detail.into(),
        }
    }

    fn firestore(error: impl std::fmt::Display) -> Self {
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, error.to_string())
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.status, Json(json!({ "detail": self.detail }))).into_response()
    }
}

#[derive(Deserialize)]
struct LimitParam {
    limit: Option<u32>,
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let app = app_router(AppState::default());

    let port = std::env::var("PORT")
        .unwrap_or_else(|_| "8000".to_owned())
        .parse::<u16>()?;
    let address = SocketAddr::from(([0, 0, 0, 0], port));
    let listener = tokio::net::TcpListener::bind(address).await?;

    println!("PokéAnalytics API listening on http://{address}");
    axum::serve(listener, app).await?;
    Ok(())
}

fn app_router(state: AppState) -> Router {
    Router::new()
        .route("/", get(home))
        .route("/health", get(health))
        .route("/analytics", get(get_analytics))
        .route("/cards", get(get_cards))
        .route("/cards/{card_id}", get(get_card))
        .route("/battles", get(get_battles))
        .route("/battles/{episode_id}", get(get_battle))
        .with_state(state)
}

async fn home() -> Json<Value> {
    Json(json!({
        "project": PROJECT_NAME,
        "message": "Pokémon TCG Analytics API is running",
        "version": VERSION
    }))
}

async fn health(State(state): State<AppState>) -> Result<Json<Value>, ApiError> {
    state
        .firestore()
        .await?
        .fluent()
        .select()
        .by_id_in("analytics")
        .one("overall_summary")
        .await
        .map_err(|error| ApiError::new(StatusCode::SERVICE_UNAVAILABLE, error.to_string()))?;

    Ok(Json(json!({
        "status": "healthy",
        "firebase": "connected"
    })))
}

async fn get_analytics(State(state): State<AppState>) -> Result<Json<Value>, ApiError> {
    let db = state.firestore().await?;
    let document = db
        .fluent()
        .select()
        .by_id_in("analytics")
        .one("overall_summary")
        .await
        .map_err(ApiError::firestore)?
        .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "Analytics not found"))?;

    Ok(Json(document_to_json(db, document, false)?))
}

async fn get_cards(
    State(state): State<AppState>,
    query: Result<Query<LimitParam>, QueryRejection>,
) -> Result<Json<Value>, ApiError> {
    let limit = parse_limit(query, 50, 1, 200)?;
    let db = state.firestore().await?;
    let documents = db
        .fluent()
        .select()
        .from("cards")
        .limit(limit)
        .query()
        .await
        .map_err(ApiError::firestore)?;

    documents_to_json(db, documents).map(Json)
}

async fn get_card(
    State(state): State<AppState>,
    Path(card_id): Path<String>,
) -> Result<Json<Value>, ApiError> {
    let db = state.firestore().await?;
    let document = db
        .fluent()
        .select()
        .by_id_in("cards")
        .one(card_id)
        .await
        .map_err(ApiError::firestore)?
        .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "Card not found"))?;

    Ok(Json(document_to_json(db, document, true)?))
}

async fn get_battles(
    State(state): State<AppState>,
    query: Result<Query<LimitParam>, QueryRejection>,
) -> Result<Json<Value>, ApiError> {
    let limit = parse_limit(query, 20, 1, 100)?;
    let db = state.firestore().await?;
    let documents = db
        .fluent()
        .select()
        .from("battles")
        .limit(limit)
        .query()
        .await
        .map_err(ApiError::firestore)?;

    documents_to_json(db, documents).map(Json)
}

async fn get_battle(
    State(state): State<AppState>,
    Path(episode_id): Path<String>,
) -> Result<Json<Value>, ApiError> {
    let db = state.firestore().await?;
    let document = db
        .fluent()
        .select()
        .by_id_in("battles")
        .one(episode_id)
        .await
        .map_err(ApiError::firestore)?
        .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "Battle not found"))?;

    Ok(Json(document_to_json(db, document, true)?))
}

fn parse_limit(
    query: Result<Query<LimitParam>, QueryRejection>,
    default: u32,
    minimum: u32,
    maximum: u32,
) -> Result<u32, ApiError> {
    let Query(params) = query.map_err(|rejection| {
        ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            format!("Invalid limit query parameter: {}", rejection.body_text()),
        )
    })?;
    let limit = params.limit.unwrap_or(default);
    if !(minimum..=maximum).contains(&limit) {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            format!("limit must be between {minimum} and {maximum}"),
        ));
    }
    Ok(limit)
}

fn documents_to_json(
    db: &FirestoreDb,
    documents: Vec<FirestoreDocument>,
) -> Result<Value, ApiError> {
    documents
        .into_iter()
        .map(|document| document_to_json(db, document, true))
        .collect::<Result<Vec<_>, _>>()
        .map(Value::from)
}

fn document_to_json(
    db: &FirestoreDb,
    document: FirestoreDocument,
    include_document_id: bool,
) -> Result<Value, ApiError> {
    let mut options = FirestoreJsonOptions::new();
    options.encoding(FirestoreJsonEncoding::Plain);
    let mut value =
        FirestoreDb::serialize_doc_to_json(db.get_documents_path(), &document, &options)
            .map_err(ApiError::firestore)?;
    let fields = value
        .as_object_mut()
        .ok_or_else(|| ApiError::firestore("Firestore document did not serialize as an object"))?;
    fields.remove("__name__");
    if include_document_id {
        let document_id = document
            .name
            .rsplit('/')
            .next()
            .filter(|id| !id.is_empty())
            .ok_or_else(|| ApiError::firestore("Firestore document has no document ID"))?;
        fields.entry("document_id").or_insert(json!(document_id));
    }

    Ok(value)
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{
        body::{Body, to_bytes},
        http::Request,
    };
    use tower::ServiceExt;

    #[tokio::test]
    async fn root_route_is_available_without_initializing_firestore() {
        let state = AppState::default();
        let db = Arc::clone(&state.db);
        let response = app_router(state)
            .oneshot(
                Request::builder()
                    .uri("/")
                    .body(Body::empty())
                    .expect("valid root request"),
            )
            .await
            .expect("router handles root request");

        assert_eq!(response.status(), StatusCode::OK);
        assert!(db.get().is_none());

        let body = to_bytes(response.into_body(), usize::MAX)
            .await
            .expect("read response body");
        let payload: Value = serde_json::from_slice(&body).expect("valid JSON response");
        assert_eq!(payload["project"], PROJECT_NAME);
    }
}
