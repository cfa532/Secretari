# Secretari (Bounny) - Full Stack Project

This repository contains the Secretari iOS app and the shared Python backend for
the iOS and Android apps. The Android client lives in the sibling `Seretari-kt`
repository.

## Project Structure

```
Secretari/
├── Secretari/                 # iOS app source code
├── server/                    # Python backend server
├── docs/                      # Project documentation
├── Secretari.xcodeproj/       # Xcode project
└── README.md                  # This file
```

## Components

### iOS App
- **Location**: `Secretari/` directory
- **Technology**: SwiftUI + SwiftData
- **Features**: Speech recognition, AI processing, in-app purchases
- **Documentation**: See `docs/` folder for detailed documentation

### Backend Server
- **Location**: `server/` directory  
- **Technology**: Python + FastAPI
- **Features**: WebSocket communication, user management, LiteLLM AI streaming, Apple purchase notifications
- **Clients**: Both the iOS app and the Android app use the `/secretari` API
- **Source**: Consolidated from `FastAPI-Langchain-OpenAPI`, branch `Secretari`
- **Setup**: See `server/README.md` for server setup instructions

## Quick Start

### iOS App Development
1. Open `Secretari.xcodeproj` in Xcode
2. Select your development team
3. Build and run on simulator or device

### Backend Server Development
1. Navigate to `server/` directory
2. Create virtual environment: `python -m venv venv`
3. Activate: `source venv/bin/activate`
4. Install dependencies: `pip install -r requirements.txt`
5. Copy `env.example` to `.env` for non-secret settings
6. Supply `OPENAI_API_KEY` and `JWT_SECRET_KEY` through the server process environment
7. Run server: `python app.py` (default port 8057)

See [server/README.md](server/README.md) for the setup commands and systemd
configuration. OpenAI keys in the old `.env` file are ignored. Model settings are reread every
five seconds, and the backend records private usage metadata for administration.

## Documentation

Comprehensive documentation is available in the `docs/` folder:
- `README.md` - Project overview
- `ARCHITECTURE.md` - Technical architecture
- `API.md` - Backend API documentation
- `SETUP.md` - Development setup guide
- `USER_GUIDE.md` - End user documentation

## Support

For help and support, contact: service@leither.uk
