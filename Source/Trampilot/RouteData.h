#pragma once

#include "CoreMinimal.h"

/** A tram stop on one track. S is the distance along the source polyline in metres (informational). */
struct FRouteStop
{
	FString Name;
	double S = 0.0;
	FVector2D EastNorth = FVector2D::ZeroVector;
};

/** One direction of travel: an ordered centreline plus the stops served on it. */
struct FRouteTrack
{
	FString Id;
	FString Line;
	double Length = 0.0;
	/** Local metres: X = east, Y = north, Z = height of the rail top (0 in old data files). */
	TArray<FVector> Points;
	TArray<FRouteStop> Stops;
};

struct FRouteBuilding
{
	double Height = 17.0;
	/** Roof on posts that is open underneath (OSM building=roof), e.g. a station canopy. */
	bool bCanopy = false;
	TArray<FVector2D> Footprint;
};

struct FRouteRoad
{
	FString Type;
	FString Name;
	double Width = 7.0;
	TArray<FVector2D> Points;
};

/**
 * Street furniture at its surveyed position, produced by Tools/zurich/build_street.py from Stadt Zürich's
 * VBZ infrastructure data, tree register and street-light register (all CC0). Local metres like the route.
 */
struct FStreetData
{
	/** Kind: 0 round broadleaf, 1 conifer, 2 plane, 3 lime, 4 columnar, 5 birch, 6 ornamental, 7 maple, 8 horse chestnut,
	 * 9 hornbeam, 10 robinia/sophora, 11 oak (Tools/build-trees.py). */
	struct FTree { FVector Position; double Crown = 6.0; double Height = 10.0; bool bConifer = false; int32 Kind = 0; };
	struct FLamp { FVector Position; double OrientationDeg = 0.0; };
	struct FMast { FVector Position; double Height = 8.0; };
	struct FShelter { FVector Position; double Length = 6.0; double Width = 1.6; double DirectionDeg = 0.0; };

	TArray<FTree> Trees;
	TArray<FLamp> Lamps;
	TArray<FMast> Masts;
	TArray<FShelter> Shelters;
	/** Zebra crossing: a point on the street, the street's direction (0 = east, 90 = north) and how far the
	 *  carriageway reaches to either side of it (Right = clockwise from the direction, seen from above). */
	struct FCrossing { FVector Position; double DirectionDeg = 0.0; double Right = 3.0; double Left = 3.0; };
	TArray<FCrossing> Crossings;
	/** What VBZ surveyed at the stops. Direction: degrees from east, counter-clockwise, along the object. */
	struct FFurniture { FVector Position; double DirectionDeg = 0.0; double Extra = 0.0; };
	TArray<FFurniture> Seats;       // Extra: length in metres
	TArray<FFurniture> Bins;
	TArray<FFurniture> Posters;
	TArray<FFurniture> Tickets;
	TArray<FFurniture> Displays;    // Extra: 1 = hangs under a shelter roof
	bool HasFurniture() const { return Seats.Num() + Bins.Num() + Posters.Num() + Tickets.Num() + Displays.Num() > 0; }
	/** Public fountains. Shape: 0 granite bowl on a foot, 1 stone pot, 2 bronze emergency fountain, 3 trough with
	 *  a column. Stone: 0 granite or gneiss, 1 light stone (artificial stone, limestone, sandstone), 2 bronze. */
	struct FFountain { FVector Position; double DirectionDeg = 0.0; int32 Shape = 3; int32 Stone = 1; };
	TArray<FFountain> Fountains;
	/** Cast iron in the road: drain gratings in the gutter and manhole covers. Direction along the kerb. */
	TArray<FFurniture> Gratings;
	TArray<FFurniture> Manholes;
	TArray<FFurniture> Bicycles;    // parked bicycles: position and direction
	/** Street name plates: the post's foot, the street's direction (degrees from east) and its name. */
	struct FStreetSign { FVector Position; double DirectionDeg = 0.0; FString Name; };
	TArray<FStreetSign> StreetSigns;
	/** House number plates beside the doors: position, direction the wall faces (degrees from east), number. */
	TArray<FStreetSign> HouseNumbers;
	/** Shop names on the fascias: middle of the fascia, direction the wall faces, name. */
	TArray<FStreetSign> ShopSigns;
	/** Contact wires as polylines. */
	TArray<TArray<FVector>> Wires;
	/** Span wires: start and end point. */
	TArray<TPair<FVector, FVector>> Spans;

	bool HasOverheadLine() const { return Wires.Num() > 0; }

	/** Raised pavements (Tools/zurich/build_pavement.py): the ground below the slabs as a triangle mesh in local
	 *  metres, and the slabs' edges with the direction away from the slab. */
	struct FPavementEdge { FVector A; FVector B; FVector2D Out; bool bKerb = false; };
	TArray<FVector> PavementVertices;
	TArray<int32> PavementTriangles;
	TArray<FPavementEdge> PavementEdges;
	double PavementLift = 0.12;
	static bool LoadPavement(const FString& Path, FStreetData& Out);

	/** Road markings (Tools/zurich/build_sumo.py): painted strokes, local metres. */
	struct FMarking { FVector A; FVector B; double Width = 0.15; };
	TArray<FMarking> Markings;
	static bool LoadMarkings(const FString& Path, FStreetData& Out);

	/** Returns false if the file does not exist or cannot be read (the street is then generated). */
	static bool LoadFromFile(const FString& Path, FStreetData& Out);
};

/**
 * Facades of the real city as rules, produced by Tools/zurich/build_facades.py from the city's 3D data and
 * building register: which part goes where on which wall, at which size and in which colours. Nothing in it
 * is a picture; the game places one instance of a part's mesh for every column and row of a rule.
 * Lengths in metres, positions in the route's local frame, colours linear.
 */
struct FFacadeData
{
	/** A part the game may place (a window, a door, a band ...). */
	struct FComponent
	{
		FString Name;
		FString Mesh;
		/** Width and height the mesh was modelled at; an instance is scaled to the size its rule asks for. */
		FVector2D Size = FVector2D(1.0, 1.0);
		/** Names of the building colours for the part's "Frame" and "Trim" surfaces. */
		FString Primary;
		FString Secondary;
		/** 0 house window, 1 shop window, 2 curtain wall. */
		int32 Glass = 0;
	};

	/** Places a component at every crossing of the columns and rows, or once per row along a span. */
	struct FRule
	{
		int32 Component = INDEX_NONE;
		/** Centre of each column, along the wall from the facade's origin. */
		TArray<double> Columns;
		/** Bottom edge of each row, above the facade's origin. */
		TArray<double> Rows;
		FVector2D Size = FVector2D(1.0, 1.0);
		bool bSpan = false;
		double SpanStart = 0.0;
		double SpanEnd = 0.0;
		/** Cells without an instance: column * 65536 + row. */
		TSet<int32> Skip;
	};

	struct FFacade
	{
		/** Lower left corner of the wall seen from the street. */
		FVector Origin = FVector::ZeroVector;
		/** Unit vector along the wall (east, north), pointing right when seen from the street. */
		FVector2D Direction = FVector2D(1.0, 0.0);
		TArray<FRule> Rules;
	};

	struct FBuilding
	{
		FString Id;
		TMap<FString, FLinearColor> Colours;
		TArray<FFacade> Facades;
	};

	TArray<FComponent> Components;
	TArray<FBuilding> Buildings;

	/** Returns false if the file does not exist or cannot be read (the walls then stay bare). */
	static bool LoadFromFile(const FString& Path, FFacadeData& Out);
};

/**
 * Where the street is alive, produced by Tools/zurich/build_traffic.py from the city's parking spaces, pavement
 * network and speed limits, and OpenStreetMap streets. Local metres like the route.
 */
struct FTrafficData
{
	/** A place and the direction to face: heading in degrees, 0 = east, 90 = north. */
	struct FSpot
	{
		FVector Position = FVector::ZeroVector;
		double HeadingDeg = 0.0;
	};

	struct FEdge
	{
		int32 A = 0;
		int32 B = 0;
		double SpeedKmh = 30.0;
		double Length = 0.0;
		TArray<FVector> Points;
		/** Distance of every point from the first one. */
		TArray<double> Along;
	};

	/** Streets or pavements as a network to wander on. */
	struct FNetwork
	{
		TArray<FVector> Nodes;
		TArray<FEdge> Edges;
		TArray<TArray<int32>> EdgesAtNode;

		/** Position and direction of travel at a distance from the edge's first point. */
		void Sample(int32 Edge, double Distance, bool bForward, FVector& OutPosition, FVector& OutDirection) const;

		/** Where to go on at a node: another edge if there is one, otherwise back the way it came. */
		int32 NextEdge(int32 Edge, int32 Node, uint32& Seed) const;
	};

	TArray<FSpot> Parked;
	TArray<FSpot> Waiting;

	/** One car's drive recorded with SUMO (Tools/zurich/build_sumo.py): a sample a second. */
	struct FDrive
	{
		double Start = 0.0;              // second of the loop at which the drive begins
		TArray<FVector> Points;          // local metres, middle of the car
		TArray<float> CompassDeg;        // 0 = north, 90 = east
	};
	TArray<FDrive> Drives;
	double DriveLoopSeconds = 0.0;

	/** A traffic light of the SUMO network: where it stands, the compass direction its drivers are heading,
	 *  and its programme. */
	struct FSignal
	{
		FVector Position;                       // local metres
		double HeadingDeg = 0.0;
		double Start = 0.0;                     // seconds into the programme at the start of the loop
		TArray<TPair<double, TCHAR>> Steps;     // seconds, colour: r, y, g, u (red and yellow)
	};
	TArray<FSignal> Signals;

	/** A signal for the tram before a junction with traffic lights: which track, how far along it (m), programme. */
	struct FTramSignal
	{
		int32 Track = 0;
		double S = 0.0;
		double Start = 0.0;
		TArray<TPair<double, TCHAR>> Steps;
	};
	TArray<FTramSignal> TramSignals;
	FNetwork Drive;
	FNetwork Walk;

	/** Returns false if the file does not exist or cannot be read (the street then stays empty). */
	static bool LoadFromFile(const FString& Path, FTrafficData& Out);
};

/**
 * Route section data produced by Tools/zurich/build_route.py.
 * All positions are metres in a local frame: X = east, Y = north, Z = up (see Tools/zurich/frame.py).
 * Track geometry: Stadt Zürich VBZ survey data (CC0); line and stops: (c) OpenStreetMap contributors (ODbL).
 */
struct FRouteData
{
	int32 Version = 1;
	FString Name;
	FString Attribution;
	/** WGS84 position of the area, for sun position and weather. */
	double Latitude = 47.3872;
	double Longitude = 8.5280;
	TArray<FRouteTrack> Tracks;
	TArray<FRouteBuilding> Buildings;
	TArray<FRouteRoad> Roads;

	/** Loads a route JSON file. Returns false and fills OutError on failure. */
	static bool LoadFromFile(const FString& Path, FRouteData& Out, FString& OutError);

	/** Converts local east/north metres to Unreal world units (cm; X = east, Y = south, Z = up). */
	static FVector ToWorld(const FVector2D& EastNorth, double ZCm = 0.0)
	{
		return FVector(EastNorth.X * 100.0, -EastNorth.Y * 100.0, ZCm);
	}

	static FVector ToWorld(const FVector& EastNorthUp)
	{
		return FVector(EastNorthUp.X * 100.0, -EastNorthUp.Y * 100.0, EastNorthUp.Z * 100.0);
	}
};
