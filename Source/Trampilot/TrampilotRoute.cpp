#include "TrampilotRoute.h"

#include "Trampilot.h"
#include "TrampilotCityCells.h"

#include "Algo/Reverse.h"
#include "Components/SplineComponent.h"
#include "Components/SpotLightComponent.h"
#include "Components/TextRenderComponent.h"
#include "CompGeom/PolygonTriangulation.h"
#include "IndexTypes.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture2D.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Misc/Paths.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonReader.h"
#include "Dom/JsonObject.h"
#include "Misc/FileHelper.h"
#include "ProceduralMeshComponent.h"

namespace
{
	const FName GeneratedTag(TEXT("TrampilotGenerated"));

	// Street lamps at night. Light levels are relative to the level's sun, which is not in physical units.
	constexpr int32 NumLampLights = 12;
	constexpr int32 NumShadowedLampLights = 3;
	constexpr float LampCandelas = 70.0f;
	constexpr float LampGlow = 10.0f;      // a lit luminaire seen from the street: at 1.6 the heads read as dark boxes at night

	// Heights above the base plane (cm). Layers sit a little apart so they never z-fight.
	constexpr double ZPath = 1.5;
	constexpr double ZKerb = 3.0;
	constexpr double ZRoad = 4.5;
	constexpr double ZTrackBed = 6.0;
	constexpr double ZGroove = 6.5;
	constexpr double ZMarking = 6.8;
	constexpr double ZRail = 7.2;

	// Track geometry (cm). VBZ runs on metre gauge: 1000 mm between the inner faces of the rail heads.
	constexpr double RailInner = 50.0;
	constexpr double RailHeadWidth = 6.5;
	constexpr double GrooveWidth = 4.0;
	constexpr double GuardWidth = 1.8;
	constexpr double TrackBedHalfWidth = 130.0;

	// Stops (cm). The tram body is 240 cm wide.
	constexpr double PlatformInner = 135.0;
	constexpr double PlatformOuter = 385.0;
	constexpr double PlatformHeight = 27.0;
	constexpr double PlatformLength = 4400.0;

	// Overhead line (cm).
	constexpr double PoleSpacing = 3800.0;
	constexpr double PoleOffset = 430.0;
	constexpr double PoleHeight = 820.0;
	constexpr double ArmHeight = 610.0;
	constexpr double WireHeight = 565.0;

	// Buildings.
	constexpr double FloorHeight = 3.3;      // m
	constexpr double BayWidth = 3.0;         // m
	constexpr double ParapetHeight = 45.0;   // cm

	uint32 Hash32(uint32 X)
	{
		X ^= X >> 16; X *= 0x7feb352dU;
		X ^= X >> 15; X *= 0x846ca68bU;
		X ^= X >> 16;
		return X;
	}

	/** Typical plaster tones along Limmatstrasse; multiplied with the plaster texture. */
	const FLinearColor FacadeTints[] = {
		FLinearColor(0.92f, 0.90f, 0.84f),   // warm white
		FLinearColor(0.85f, 0.83f, 0.78f),   // light sand
		FLinearColor(0.78f, 0.74f, 0.64f),   // sandstone
		FLinearColor(0.80f, 0.80f, 0.80f),   // light grey
		FLinearColor(0.62f, 0.63f, 0.65f),   // grey
		FLinearColor(0.86f, 0.80f, 0.62f),   // pale yellow
		FLinearColor(0.80f, 0.66f, 0.58f),   // salmon
		FLinearColor(0.60f, 0.66f, 0.62f),   // grey green
		FLinearColor(0.88f, 0.86f, 0.80f),   // off white
		FLinearColor(0.55f, 0.36f, 0.30f),   // brick red
	};
}

/**
 * Vertex/index buffers for one procedural mesh section.
 * Triangles are wound automatically so that they face along their vertex normal.
 */
struct FTrampilotMeshBuffers
{
	TArray<FVector> Vertices;
	TArray<int32> Triangles;
	TArray<FVector> Normals;
	TArray<FVector2D> UV0;
	TArray<FVector2D> UV1;
	TArray<FLinearColor> Colors;
	TArray<FProcMeshTangent> Tangents;

	bool IsEmpty() const { return Triangles.Num() == 0; }

	int32 AddVertex(const FVector& P, const FVector& N, const FVector& TangentX,
		const FLinearColor& Color = FLinearColor::White, const FVector2D& GridUV = FVector2D::ZeroVector,
		const FVector2D& TextureUV = FVector2D::ZeroVector)
	{
		UV0.Add(TextureUV);   // only walls need it; horizontal surfaces are mapped by world position
		UV1.Add(GridUV);
		Normals.Add(N);
		Colors.Add(Color);
		Tangents.Emplace(TangentX, false);
		return Vertices.Add(P);
	}

	void AddTriangle(int32 A, int32 B, int32 C)
	{
		// Unreal's front face is the one whose (C-A) x (B-A) points at the viewer.
		const FVector Face = (Vertices[C] - Vertices[A]) ^ (Vertices[B] - Vertices[A]);
		if ((Face | Normals[A]) < 0.0)
		{
			Swap(B, C);
		}
		Triangles.Append({ A, B, C });
	}

	/** Quad with corners in order around the edge. */
	void AddQuad(const FVector& A, const FVector& B, const FVector& C, const FVector& D, const FVector& N,
		const FVector& TangentX = FVector::ForwardVector, const FLinearColor& Color = FLinearColor::White)
	{
		const int32 I0 = AddVertex(A, N, TangentX, Color);
		const int32 I1 = AddVertex(B, N, TangentX, Color);
		const int32 I2 = AddVertex(C, N, TangentX, Color);
		const int32 I3 = AddVertex(D, N, TangentX, Color);
		AddTriangle(I0, I1, I2);
		AddTriangle(I0, I2, I3);
	}

	/** Vertical wall from A to B (ground points) between Z0 and Z1, with facade grid coordinates. */
	void AddWall(const FVector& A, const FVector& B, double Z0, double Z1, const FVector& Out, const FLinearColor& Color,
		double Bays, double Floor0, double Floor1)
	{
		const FVector Along = (B - A).GetSafeNormal();
		// Plaster texture: one tile per 3 m, starting at each wall's first corner.
		constexpr double Tile = 300.0;
		const double U1 = FVector::Dist2D(A, B) / Tile;
		const double V0 = -Z0 / Tile;
		const double V1 = -Z1 / Tile;
		const int32 I0 = AddVertex(FVector(A.X, A.Y, Z0), Out, Along, Color, FVector2D(0.0, Floor0), FVector2D(0.0, V0));
		const int32 I1 = AddVertex(FVector(B.X, B.Y, Z0), Out, Along, Color, FVector2D(Bays, Floor0), FVector2D(U1, V0));
		const int32 I2 = AddVertex(FVector(B.X, B.Y, Z1), Out, Along, Color, FVector2D(Bays, Floor1), FVector2D(U1, V1));
		const int32 I3 = AddVertex(FVector(A.X, A.Y, Z1), Out, Along, Color, FVector2D(0.0, Floor1), FVector2D(0.0, V1));
		AddTriangle(I0, I1, I2);
		AddTriangle(I0, I2, I3);
	}

	/** Box in a local frame: Origin + AxisX * x + AxisY * y + up * z. */
	void AddBox(const FVector& Origin, const FVector& AxisX, const FVector& AxisY,
		double X0, double X1, double Y0, double Y1, double Z0, double Z1)
	{
		auto P = [&](double X, double Y, double Z) { return Origin + AxisX * X + AxisY * Y + FVector(0.0, 0.0, Z); };
		AddQuad(P(X0, Y0, Z1), P(X1, Y0, Z1), P(X1, Y1, Z1), P(X0, Y1, Z1), FVector::UpVector, AxisX);     // top
		AddQuad(P(X0, Y0, Z0), P(X1, Y0, Z0), P(X1, Y1, Z0), P(X0, Y1, Z0), -FVector::UpVector, AxisX);    // bottom
		AddQuad(P(X0, Y0, Z0), P(X1, Y0, Z0), P(X1, Y0, Z1), P(X0, Y0, Z1), -AxisY, AxisX);
		AddQuad(P(X0, Y1, Z0), P(X1, Y1, Z0), P(X1, Y1, Z1), P(X0, Y1, Z1), AxisY, AxisX);
		AddQuad(P(X0, Y0, Z0), P(X0, Y1, Z0), P(X0, Y1, Z1), P(X0, Y0, Z1), -AxisX, AxisY);
		AddQuad(P(X1, Y0, Z0), P(X1, Y1, Z0), P(X1, Y1, Z1), P(X1, Y0, Z1), AxisX, AxisY);
	}

	/** Square tube between two points (wires, arms). */
	void AddTube(const FVector& P0, const FVector& P1, double HalfSize)
	{
		const FVector Dir = (P1 - P0).GetSafeNormal();
		if (Dir.IsNearlyZero())
		{
			return;
		}
		FVector Side = (Dir ^ FVector::UpVector).GetSafeNormal();
		if (Side.IsNearlyZero())
		{
			Side = FVector::RightVector;
		}
		const FVector Up = (Side ^ Dir).GetSafeNormal();
		const FVector S = Side * HalfSize;
		const FVector U = Up * HalfSize;
		AddQuad(P0 - S + U, P1 - S + U, P1 + S + U, P0 + S + U, Up, Dir);
		AddQuad(P0 - S - U, P1 - S - U, P1 + S - U, P0 + S - U, -Up, Dir);
		AddQuad(P0 + S - U, P1 + S - U, P1 + S + U, P0 + S + U, Side, Dir);
		AddQuad(P0 - S - U, P1 - S - U, P1 - S + U, P0 - S + U, -Side, Dir);
	}

	/** Round side from radius R0 at height Z0 to R1 at Z1 around Base: a cone, a bowl's wall, a foot. Inward
	 *  faces the axis (the inside of a basin). */
	void AddFrustum(const FVector& Base, double R0, double R1, double Z0, double Z1, int32 Sides, bool bInward = false)
	{
		const double Slope = (R0 - R1) / FMath::Max(Z1 - Z0, 1.0);
		for (int32 i = 0; i < Sides; ++i)
		{
			const double A0 = 2.0 * UE_DOUBLE_PI * i / Sides;
			const double A1 = 2.0 * UE_DOUBLE_PI * (i + 1) / Sides;
			const FVector D0(FMath::Cos(A0), FMath::Sin(A0), 0.0);
			const FVector D1(FMath::Cos(A1), FMath::Sin(A1), 0.0);
			const FVector N = ((D0 + D1).GetSafeNormal() + FVector(0.0, 0.0, Slope)).GetSafeNormal() * (bInward ? -1.0 : 1.0);
			AddQuad(Base + D0 * R0 + FVector(0, 0, Z0), Base + D1 * R0 + FVector(0, 0, Z0),
				Base + D1 * R1 + FVector(0, 0, Z1), Base + D0 * R1 + FVector(0, 0, Z1), N, (D1 - D0).GetSafeNormal());
		}
	}

	/** Flat ring between two radii at height Z, facing up (a disc when Inner is 0): rims, water surfaces. */
	void AddRing(const FVector& Base, double Inner, double Outer, double Z, int32 Sides)
	{
		for (int32 i = 0; i < Sides; ++i)
		{
			const double A0 = 2.0 * UE_DOUBLE_PI * i / Sides;
			const double A1 = 2.0 * UE_DOUBLE_PI * (i + 1) / Sides;
			const FVector D0(FMath::Cos(A0), FMath::Sin(A0), 0.0);
			const FVector D1(FMath::Cos(A1), FMath::Sin(A1), 0.0);
			const FVector Up(0.0, 0.0, Z);
			AddQuad(Base + Up + D0 * Inner, Base + Up + D1 * Inner, Base + Up + D1 * Outer, Base + Up + D0 * Outer,
				FVector::UpVector, (D1 - D0).GetSafeNormal());
		}
	}

	/** Upright prism (poles). */
	void AddPrism(const FVector& Base, double Radius, int32 Sides, double Height)
	{
		for (int32 i = 0; i < Sides; ++i)
		{
			const double A0 = 2.0 * UE_DOUBLE_PI * i / Sides;
			const double A1 = 2.0 * UE_DOUBLE_PI * (i + 1) / Sides;
			const FVector D0(FMath::Cos(A0), FMath::Sin(A0), 0.0);
			const FVector D1(FMath::Cos(A1), FMath::Sin(A1), 0.0);
			const FVector N = (D0 + D1).GetSafeNormal();
			const FVector P0 = Base + D0 * Radius;
			const FVector P1 = Base + D1 * Radius;
			AddQuad(P0, P1, P1 + FVector(0, 0, Height), P0 + FVector(0, 0, Height), N, (P1 - P0).GetSafeNormal());
		}
	}

	/**
	 * Band that follows the spline between distances S0..S1, from lateral offset OffA to OffB
	 * (positive = right of the travel direction), between heights Z0..Z1.
	 * If Z1 > Z0 the band gets sides and end caps, otherwise only the top face at Z1.
	 * Sides go to SideTarget when given (vertical faces need a material that is not mapped from above).
	 */
	void AddSplineBand(const USplineComponent& Spline, double S0, double S1, double OffA, double OffB, double Z0, double Z1, double Step,
		FTrampilotMeshBuffers* SideTarget = nullptr)
	{
		FTrampilotMeshBuffers& Sides = SideTarget ? *SideTarget : *this;
		const double Length = Spline.GetSplineLength();
		S0 = FMath::Clamp(S0, 0.0, Length);
		S1 = FMath::Clamp(S1, 0.0, Length);
		if (S1 - S0 < 1.0)
		{
			return;
		}
		const bool bSolid = Z1 - Z0 > 0.5;
		const int32 Count = FMath::Max(1, FMath::CeilToInt((S1 - S0) / Step));
		const FVector Top(0.0, 0.0, Z1);
		const FVector Bottom(0.0, 0.0, Z0);

		FVector PrevA = FVector::ZeroVector, PrevB = FVector::ZeroVector;
		for (int32 i = 0; i <= Count; ++i)
		{
			const double S = FMath::Lerp(S0, S1, double(i) / Count);
			FVector Loc = Spline.GetLocationAtDistanceAlongSpline(S, ESplineCoordinateSpace::Local);
			FVector Right = Spline.GetRightVectorAtDistanceAlongSpline(S, ESplineCoordinateSpace::Local);
			Right.Z = 0.0;
			Right = Right.GetSafeNormal();
			const FVector Forward(Right.Y, -Right.X, 0.0);   // heights Z0/Z1 are measured from the rail top at this point
			const FVector A = Loc + Right * OffA;
			const FVector B = Loc + Right * OffB;
			if (i == 0 && bSolid)
			{
				Sides.AddQuad(A + Bottom, B + Bottom, B + Top, A + Top, -Forward, Right);
			}
			if (i > 0)
			{
				AddQuad(PrevA + Top, PrevB + Top, B + Top, A + Top, FVector::UpVector, Forward);
				if (bSolid)
				{
					const FVector SideA = OffA < OffB ? -Right : Right;
					Sides.AddQuad(PrevA + Bottom, A + Bottom, A + Top, PrevA + Top, SideA, Forward);
					Sides.AddQuad(PrevB + Bottom, B + Bottom, B + Top, PrevB + Top, -SideA, Forward);
				}
			}
			if (i == Count && bSolid)
			{
				Sides.AddQuad(A + Bottom, B + Bottom, B + Top, A + Top, Forward, Right);
			}
			PrevA = A;
			PrevB = B;
		}
	}
};

namespace
{
	/** Position and horizontal frame of the track at a distance along the spline (actor space). */
	struct FTrackFrame
	{
		FVector Location;
		FVector Forward;
		FVector Right;

		FTrackFrame(const USplineComponent& Spline, double Distance)
		{
			const double S = FMath::Clamp(Distance, 0.0, double(Spline.GetSplineLength()));
			Location = Spline.GetLocationAtDistanceAlongSpline(S, ESplineCoordinateSpace::Local);
			Right = Spline.GetRightVectorAtDistanceAlongSpline(S, ESplineCoordinateSpace::Local);
			Right.Z = 0.0;
			Right = Right.GetSafeNormal();
			Forward = FVector(Right.Y, -Right.X, 0.0);   // right is forward turned 90 degrees clockwise seen from above
		}
	};
}

ATrampilotRoute::ATrampilotRoute()
{
	PrimaryActorTick.bCanEverTick = false;
	SceneRoot = CreateDefaultSubobject<USceneComponent>(TEXT("Root"));
	SceneRoot->SetMobility(EComponentMobility::Static);   // the city never moves; static parts may attach to it
	RootComponent = SceneRoot;
}

void ATrampilotRoute::OnConstruction(const FTransform& Transform)
{
	Super::OnConstruction(Transform);
	Build();
}

void ATrampilotRoute::BeginPlay()
{
	Super::BeginPlay();
	if (!bBuilt)
	{
		Build();
	}
}

void ATrampilotRoute::ClearGenerated()
{
	TArray<UActorComponent*> Components;
	GetComponents(Components);
	for (UActorComponent* Component : Components)
	{
		if (Component && Component->ComponentHasTag(GeneratedTag))
		{
			Component->DestroyComponent();
		}
	}
	TrackSplines.Reset();
	RouteGroundTiles.Reset();
	CityCells = nullptr;
	StopDistances.Reset();
	Materials.Reset();
	LampLights.Reset();
	LampPositions.Reset();
	LampHeadMaterial = nullptr;
	AppliedNight = -1.0f;
	bBuilt = false;
}

void ATrampilotRoute::BuildHinterland()
{
	// Beyond the modelled district the view ran into an empty blue void. Around it now lies the Limmat valley as
	// a low ring of land, and the wooded hills that close every view in Zurich, at about their real places and
	// heights (local metres; z = height above sea level - 400 m): KÃ¤ferberg and Waidberg to the north,
	// HÃ¶nggerberg to the north-west, ZÃ¼richberg to the east, the long Uetliberg ridge to the south-west.
	struct FHill { double X, Y, SigmaAlong, SigmaAcross, AngleDeg, Height; };
	const FHill Hills[] = {
		{ 900.0, 1500.0, 900.0, 700.0, 30.0, 170.0 },       // KÃ¤ferberg / Waid
		{ -1500.0, 1400.0, 1000.0, 700.0, 10.0, 140.0 },    // HÃ¶nggerberg
		{ 3600.0, 900.0, 2200.0, 1200.0, 60.0, 250.0 },     // ZÃ¼richberg / Adlisberg
		{ -2400.0, -4800.0, 3200.0, 650.0, 80.0, 460.0 },   // Uetliberg ridge, running north-south
		{ -6000.0, 2500.0, 2500.0, 1200.0, 40.0, 180.0 },   // Altberg and the hills down the valley
		{ 1500.0, -9000.0, 4000.0, 1500.0, 70.0, 250.0 },   // across the lake: the Pfannenstiel side
	};
	// Near the section the real terrain: swissALTI3D on a 5 m grid (Tools/zurich/fetch_terrain.py), blended into
	// the approximate hills over its last 300 m.
	struct FDtm { double X0 = 0.0, Y1 = 0.0, Cell = 5.0; int32 Rows = 0, Cols = 0; TArray<float> H; } Dtm;
	{
		FString Text;
		const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / DataFile.Replace(TEXT("Route_"), TEXT("Hinterland_")));
		TSharedPtr<FJsonObject> Root;
		if (FFileHelper::LoadFileToString(Text, *Path) && FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) && Root.IsValid())
		{
			Dtm.X0 = Root->GetNumberField(TEXT("x0"));
			Dtm.Y1 = Root->GetNumberField(TEXT("y1"));
			Dtm.Cell = Root->GetNumberField(TEXT("cell"));
			Dtm.Rows = int32(Root->GetNumberField(TEXT("rows")));
			Dtm.Cols = int32(Root->GetNumberField(TEXT("cols")));
			Dtm.H.Reserve(Dtm.Rows * Dtm.Cols);
			for (const TSharedPtr<FJsonValue>& Row : Root->GetArrayField(TEXT("heights")))
			{
				for (const TSharedPtr<FJsonValue>& Value : Row->AsArray())
				{
					Dtm.H.Add(float(Value->AsNumber() / 10.0));
				}
			}
			if (Dtm.H.Num() != Dtm.Rows * Dtm.Cols)
			{
				Dtm.H.Reset();
			}
		}
	}
	// returns false outside; Weight: 1 inside, falling to 0 over the last 300 m of the grid
	auto DtmAt = [&Dtm](double X, double Y, double& OutZ, double& OutWeight)
	{
		if (Dtm.H.Num() == 0)
		{
			return false;
		}
		const double FX = (X - Dtm.X0) / Dtm.Cell, FY = (Dtm.Y1 - Y) / Dtm.Cell;
		if (FX < 0.0 || FY < 0.0 || FX >= Dtm.Cols - 1 || FY >= Dtm.Rows - 1)
		{
			return false;
		}
		const int32 C = int32(FX), R = int32(FY);
		const double TX = FX - C, TY = FY - R;
		auto H = [&Dtm](int32 Row, int32 Col) { return double(Dtm.H[Row * Dtm.Cols + Col]); };
		OutZ = FMath::Lerp(FMath::Lerp(H(R, C), H(R, C + 1), TX), FMath::Lerp(H(R + 1, C), H(R + 1, C + 1), TX), TY);
		const double Edge = FMath::Min(FMath::Min(FX, Dtm.Cols - 1 - FX), FMath::Min(FY, Dtm.Rows - 1 - FY)) * Dtm.Cell;
		OutWeight = FMath::Clamp(Edge / 300.0, 0.0, 1.0);
		return !FMath::IsNaN(OutZ);
	};
	auto HeightAt = [&](double X, double Y)
	{
		double Z = 0.0;
		for (const FHill& Hill : Hills)
		{
			const double A = FMath::DegreesToRadians(Hill.AngleDeg);
			const double DX = X - Hill.X, DY = Y - Hill.Y;
			const double U = (DX * FMath::Cos(A) + DY * FMath::Sin(A)) / Hill.SigmaAlong;
			const double V = (-DX * FMath::Sin(A) + DY * FMath::Cos(A)) / Hill.SigmaAcross;
			Z = FMath::Max(Z, Hill.Height * FMath::Exp(-0.5 * (U * U + V * V)));
		}
		return Z;
	};
	FBox2D Bounds(ForceInit);
	for (const FRouteTrack& Track : Data.Tracks)
	{
		for (const FVector& P : Track.Points)
		{
			Bounds += FVector2D(P.X, P.Y);
		}
	}
	const FVector2D Centre = Bounds.GetCenter();
	// Every 20th track point, to tell how far a ring point lies from the modelled streets: the ring's triangles are
	// tens of metres wide out where the route has grown, and on a slope such a triangle cut up through the city's
	// ground (Stampfenbachplatz). Under the city (within 200 m of the track) the ring sinks well out of sight.
	TArray<FVector2D> TrackSamples;
	for (const FRouteTrack& Track : Data.Tracks)
	{
		for (int32 I = 0; I < Track.Points.Num(); I += 20)
		{
			TrackSamples.Add(FVector2D(Track.Points[I].X, Track.Points[I].Y));
		}
	}
	auto DistanceToTrack = [&TrackSamples](double X, double Y)
	{
		double Best = TNumericLimits<double>::Max();
		for (const FVector2D& T : TrackSamples)
		{
			Best = FMath::Min(Best, FVector2D::DistSquared(T, FVector2D(X, Y)));
		}
		return FMath::Sqrt(Best);
	};
	constexpr int32 Rings = 70, Segments = 240;      // fine enough near the city for the measured terrain
	const double Inner = 120.0, Outer = 14000.0;     // m; reaches in under the city's own ground (which lies above it), so no gap shows between them
	TArray<FVector> Points;
	Points.SetNum((Rings + 1) * Segments);
	for (int32 R = 0; R <= Rings; ++R)
	{
		const double Radius = Inner * FMath::Pow(Outer / Inner, double(R) / Rings);
		for (int32 S = 0; S < Segments; ++S)
		{
			const double A = 2.0 * PI * S / Segments;
			const double X = Centre.X + Radius * FMath::Cos(A), Y = Centre.Y + Radius * FMath::Sin(A);
			// the valley floor stays a little below the city's ground; the hills rise out of it further away
			const double Fade = FMath::Clamp((Radius - Inner) / 500.0, 0.0, 1.0);
			double Z = -1.0 + HeightAt(X, Y) * Fade;
			double Real = 0.0, Weight = 0.0;
			if (DtmAt(X, Y, Real, Weight))
			{
				// a little below the measured ground, so that the city's own ground (and its streets) stay on top
				Z = FMath::Lerp(Z, Real - 1.6, Weight);
			}
			const double Under = 1.0 - FMath::Clamp((DistanceToTrack(X, Y) - 200.0) / 100.0, 0.0, 1.0);
			Z -= 8.0 * Under;
			// Where the city cells are (UTrampilotCityCells: loaded cells near the camera, their far ground
			// elsewhere, both with the real terrain) the ring stays below the lowest ground of the cells in reach:
			// it shows only outside the cells. The reach grows with the size of the ring's triangles, so no
			// triangle crosses a cell with a corner left up.
			double Lowest = 0.0;
			if (CityCells && CityCells->LowestGround(X, Y, 0.09 * Radius, Lowest))
			{
				Z = FMath::Min(Z, Lowest - 3.0);
			}
			Points[R * Segments + S] = FRouteData::ToWorld(FVector(X, Y, Z));
		}
	}
	// Smooth shading: a normal per grid point from its neighbours (flat quads showed the hills as steps), one
	// shared vertex per point.
	FTrampilotMeshBuffers Land;
	TArray<int32> Index;
	Index.SetNum(Points.Num());
	for (int32 R = 0; R <= Rings; ++R)
	{
		for (int32 S = 0; S < Segments; ++S)
		{
			const FVector& P = Points[R * Segments + S];
			const FVector& Left = Points[R * Segments + (S + Segments - 1) % Segments];
			const FVector& Right = Points[R * Segments + (S + 1) % Segments];
			const FVector& In = Points[FMath::Max(R - 1, 0) * Segments + S];
			const FVector& Out = Points[FMath::Min(R + 1, Rings) * Segments + S];
			FVector N = FVector::CrossProduct(Out - In, Right - Left).GetSafeNormal();
			if (N.Z < 0.0)
			{
				N = -N;
			}
			// the outer districts' roofs and gardens on the valley floor, woods on the slopes
			const double Rise = FMath::Clamp((P.Z / 100.0 - 5.0) / 60.0, 0.0, 1.0);
			const FLinearColor Colour = FLinearColor::LerpUsingHSV(FLinearColor(0.065f, 0.066f, 0.058f), FLinearColor(0.03f, 0.045f, 0.026f), float(Rise));
			Index[R * Segments + S] = Land.AddVertex(P, N, FVector::ForwardVector, Colour);
		}
	}
	for (int32 R = 0; R < Rings; ++R)
	{
		for (int32 S = 0; S < Segments; ++S)
		{
			const int32 S1 = (S + 1) % Segments;
			const int32 A = Index[R * Segments + S], B = Index[R * Segments + S1];
			const int32 C = Index[(R + 1) * Segments + S1], D = Index[(R + 1) * Segments + S];
			Land.AddTriangle(A, B, C);
			Land.AddTriangle(A, C, D);
		}
	}
	// the SWISSIMAGE orthophoto draped over it where there is one (M_Hinterland, Tools/import-hinterland.py)
	AddMesh(TEXT("Hinterland"), Land, SurfaceMaterial(TEXT("M_Hinterland"), FLinearColor(0.07f, 0.08f, 0.06f), 0.95f), false);
}

void ATrampilotRoute::Build()
{
	ClearGenerated();

	const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / DataFile);
	FString Error;
	if (!FRouteData::LoadFromFile(Path, Data, Error))
	{
		UE_LOG(LogTrampilot, Error, TEXT("%s"), *Error);
		return;
	}

	// The real city (meshes built from Stadt ZÃ¼rich's 3D data) replaces the generated ground, roads and buildings.
	const bool bWantRealCity = bUseRealCity && !FParse::Param(FCommandLine::Get(), TEXT("GeneratedCity"));
	const bool bPhotoWalls = FParse::Param(FCommandLine::Get(), TEXT("PhotoWalls"));
	const int32 NumCityMeshes = bWantRealCity ? SpawnCityMeshes(bPhotoWalls) : 0;
	bRealCity = NumCityMeshes > 0;
	const int32 NumCityCells = bRealCity && !FParse::Param(FCommandLine::Get(), TEXT("NoCells")) ? SpawnCityCells() : 0;
	const int32 NumFacadeParts = bRealCity && !bPhotoWalls ? BuildFacades() : 0;

	// Street furniture at surveyed positions belongs to the real city; without it the overhead line is generated.
	const FString StreetPath = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / DataFile.Replace(TEXT("Route_"), TEXT("Street_")));
	const bool bRealStreet = bRealCity && FStreetData::LoadFromFile(StreetPath, Street);
	if (bRealStreet)
	{
		FStreetData::LoadPavement(StreetPath.Replace(TEXT("Street_"), TEXT("Pavement_")), Street);
		FStreetData::LoadMarkings(StreetPath.Replace(TEXT("Street_"), TEXT("Markings_")), Street);
	}

	BuildTracks();
	BuildStops();
	if (bRealStreet)
	{
		BuildRealStreet();
	}
	if (bBuildOverheadLine && !(bRealStreet && Street.HasOverheadLine()))
	{
		BuildOverheadLine();
	}
	if (bRealCity)
	{
		BuildHinterland();
	}
	if (!bRealCity)
	{
		BuildGround();
		if (bBuildCity)
		{
			BuildRoads();
			BuildBuildings();
		}
	}
	bBuilt = true;
	UE_LOG(LogTrampilot, Log, TEXT("Route '%s' built: %d tracks, %s"), *Data.Name, Data.Tracks.Num(),
		bRealCity ? *FString::Printf(TEXT("real city with %d meshes, %d facade parts and %d city cells to load round the camera"), NumCityMeshes, NumFacadeParts, NumCityCells)
		          : *FString::Printf(TEXT("generated city with %d buildings, %d roads"), Data.Buildings.Num(), Data.Roads.Num()));
}

int32 ATrampilotRoute::BuildFacades()
{
	const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / DataFile.Replace(TEXT("Route_"), TEXT("Facades_")));
	FFacadeData Facades;
	if (!FFacadeData::LoadFromFile(Path, Facades))
	{
		return 0;
	}

	// One instanced component per part: thousands of windows cost a handful of draw calls.
	// Per-instance data: 0-2 primary colour, 3 random number, 4-6 secondary colour, 7 kind of glass.
	constexpr int32 NumFloats = 8;
	struct FBatch
	{
		UStaticMesh* Mesh = nullptr;
		TArray<FTransform> Transforms;
		TArray<float> Floats;
	};
	TArray<FBatch> Batches;
	Batches.SetNum(Facades.Components.Num());
	for (int32 Index = 0; Index < Batches.Num(); ++Index)
	{
		Batches[Index].Mesh = LoadObject<UStaticMesh>(nullptr, *Facades.Components[Index].Mesh, nullptr, LOAD_NoWarn | LOAD_Quiet);
		if (!Batches[Index].Mesh)
		{
			UE_LOG(LogTrampilot, Warning, TEXT("Facade part %s is missing (run Tools/import-facades.py)"), *Facades.Components[Index].Mesh);
		}
	}

	const FLinearColor Grey(0.4f, 0.4f, 0.4f);
	uint32 Serial = 0;
	for (const FFacadeData::FBuilding& Building : Facades.Buildings)
	{
		for (const FFacadeData::FFacade& Facade : Building.Facades)
		{
			// Parts are modelled with X along the wall and Y towards the street. Local north is world -Y.
			const FVector Along(Facade.Direction.X, Facade.Direction.Y, 0.0);
			const FRotator Rotation(0.0, FMath::RadiansToDegrees(FMath::Atan2(-Facade.Direction.Y, Facade.Direction.X)), 0.0);
			for (const FFacadeData::FRule& Rule : Facade.Rules)
			{
				if (!Batches.IsValidIndex(Rule.Component) || !Batches[Rule.Component].Mesh)
				{
					continue;
				}
				const FFacadeData::FComponent& Part = Facades.Components[Rule.Component];
				FBatch& Batch = Batches[Rule.Component];
				const FLinearColor* Found = Building.Colours.Find(Part.Primary);
				const FLinearColor Primary = Found ? *Found : Grey;
				Found = Building.Colours.Find(Part.Secondary);
				const FLinearColor Secondary = Found ? *Found : Grey;
				auto Add = [&](double U, double V, double Width, double Height)
				{
					const FVector Local = Facade.Origin + Along * U + FVector(0.0, 0.0, V);
					Batch.Transforms.Emplace(Rotation, FRouteData::ToWorld(Local), FVector(Width / Part.Size.X, 1.0, Height / Part.Size.Y));
					const float Random = float(Hash32(++Serial * 2654435761u) & 0xFFFFu) / 65535.0f;
					Batch.Floats.Append({ Primary.R, Primary.G, Primary.B, Random, Secondary.R, Secondary.G, Secondary.B, float(Part.Glass) });
				};
				if (Rule.bSpan)
				{
					for (const double V : Rule.Rows)
					{
						Add((Rule.SpanStart + Rule.SpanEnd) / 2.0, V, Rule.SpanEnd - Rule.SpanStart, Rule.Size.Y);
					}
					continue;
				}
				for (int32 Column = 0; Column < Rule.Columns.Num(); ++Column)
				{
					for (int32 Row = 0; Row < Rule.Rows.Num(); ++Row)
					{
						if (!Rule.Skip.Contains(Column * 65536 + Row))
						{
							Add(Rule.Columns[Column], Rule.Rows[Row], Rule.Size.X, Rule.Size.Y);
						}
					}
				}
			}
		}
	}

	int32 Count = 0;
	for (int32 Index = 0; Index < Batches.Num(); ++Index)
	{
		FBatch& Batch = Batches[Index];
		if (!Batch.Mesh || Batch.Transforms.Num() == 0)
		{
			continue;
		}
		UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(this,
			MakeUniqueObjectName(this, UInstancedStaticMeshComponent::StaticClass(), FName(*(TEXT("Facade_") + Facades.Components[Index].Name))), RF_Transient);
		Instances->ComponentTags.Add(GeneratedTag);
		Instances->SetupAttachment(SceneRoot);
		Instances->SetMobility(EComponentMobility::Static);
		Instances->SetStaticMesh(Batch.Mesh);
		Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Instances->SetNumCustomDataFloats(NumFloats);
		Instances->AddInstances(Batch.Transforms, false);
		for (int32 Instance = 0; Instance < Batch.Transforms.Num(); ++Instance)
		{
			Instances->SetCustomData(Instance, MakeArrayView(&Batch.Floats[Instance * NumFloats], NumFloats));
		}
		Instances->RegisterComponent();
		Count += Batch.Transforms.Num();
	}
	return Count;
}

void ATrampilotRoute::UpdateDepartures(double GameSeconds)
{
	// Lines 4, 13 and 17 run every 7 to 8 minutes in the day; each display counts down to its next trams
	// (a fixed offset per stop, so neighbouring stops differ). "0'" shows as the tram symbol's place: "jetzt".
	struct FLine { const TCHAR* Number; const TCHAR* Destination; double Every; double Offset; };
	static const FLine Lines[] = { { TEXT("17"), TEXT("Werdh\u00f6lzli"), 450.0, 40.0 }, { TEXT("4"), TEXT("Tiefenbrunnen"), 450.0, 230.0 },
		{ TEXT("13"), TEXT("Albisg\u00fctli"), 450.0, 340.0 } };
	for (int32 Index = 0; Index < DepartureTexts.Num(); ++Index)
	{
		if (!DepartureTexts[Index])
		{
			continue;
		}
		const double Shift = double(DepartureSeeds[Index] % 400u);
		TArray<TPair<double, int32>> Next;
		for (int32 Line = 0; Line < UE_ARRAY_COUNT(Lines); ++Line)
		{
			const double Phase = FMath::Fmod(GameSeconds + Shift + Lines[Line].Offset, Lines[Line].Every);
			Next.Emplace(Lines[Line].Every - Phase, Line);
		}
		Next.Sort([](const TPair<double, int32>& A, const TPair<double, int32>& B) { return A.Key < B.Key; });
		FString Text;
		for (const TPair<double, int32>& Each : Next)
		{
			const int32 Minutes = FMath::FloorToInt32(Each.Key / 60.0);
			Text += FString::Printf(TEXT("%-3s %-14s %s\n"), Lines[Each.Value].Number, Lines[Each.Value].Destination,
				Minutes <= 0 ? TEXT("  *") : *FString::Printf(TEXT("%2d'"), Minutes));
		}
		DepartureTexts[Index]->SetText(FText::FromString(Text.TrimEnd()));
	}
}

void ATrampilotRoute::SetNight(float Night, const FVector& ViewLocation)
{
	const double Now = GetWorld() ? GetWorld()->GetTimeSeconds() : 0.0;
	if (FMath::IsNearlyEqual(Night, AppliedNight, 0.005f) && (Night < 0.05f || Now < NextLampUpdate))
	{
		return;
	}
	AppliedNight = Night;
	NextLampUpdate = Now + 0.5;

	if (LampHeadMaterial)
	{
		LampHeadMaterial->SetVectorParameterValue(TEXT("Emissive"), FLinearColor(1.0f, 0.86f, 0.66f));
		LampHeadMaterial->SetScalarParameterValue(TEXT("EmissiveStrength"), Night * LampGlow);
	}
	// the street's own lamps and those of the city cells shown round the camera
	TArray<FVector> Positions = LampPositions;
	if (CityCells)
	{
		CityCells->GatherLampLights(Positions);
	}
	if (Night < 0.05f || Positions.Num() == 0)
	{
		for (USpotLightComponent* Light : LampLights)
		{
			Light->SetVisibility(false);
		}
		return;
	}

	// The pool goes to the lamps nearest to the viewer, the shadow-casting ones first.
	const FVector View = GetActorTransform().InverseTransformPosition(ViewLocation);
	TArray<int32> Order;
	Order.Reserve(Positions.Num());
	for (int32 Index = 0; Index < Positions.Num(); ++Index)
	{
		Order.Add(Index);
	}
	Order.Sort([&Positions, &View](int32 A, int32 B)
	{
		return FVector::DistSquared2D(Positions[A], View) < FVector::DistSquared2D(Positions[B], View);
	});
	// Fade the outermost lights so that none switches on or off at full strength.
	const double Reach = FVector::Dist2D(Positions[Order[FMath::Min(LampLights.Num(), Order.Num()) - 1]], View);
	for (int32 Index = 0; Index < LampLights.Num(); ++Index)
	{
		USpotLightComponent* Light = LampLights[Index];
		if (!Order.IsValidIndex(Index))
		{
			Light->SetVisibility(false);
			continue;
		}
		const FVector& Position = Positions[Order[Index]];
		const double Fade = FMath::Clamp((Reach - FVector::Dist2D(Position, View)) / FMath::Max(Reach * 0.25, 1.0), 0.0, 1.0);
		Light->SetRelativeLocation(Position);
		Light->SetIntensity(LampCandelas * Night * float(Fade));
		Light->SetVisibility(Fade > 0.01);
	}
}

int32 ATrampilotRoute::SpawnCityMeshes(bool bPhotoWalls)
{
	IAssetRegistry& Registry = FModuleManager::LoadModuleChecked<FAssetRegistryModule>(TEXT("AssetRegistry")).Get();
	Registry.ScanPathsSynchronous({ TEXT("/Game/City") }, false);
	FARFilter Filter;
	Filter.PackagePaths.Add(TEXT("/Game/City"));
	Filter.bRecursivePaths = true;
	Filter.ClassPaths.Add(UStaticMesh::StaticClass()->GetClassPathName());
	TArray<FAssetData> Assets;
	Registry.GetAssets(Filter, Assets);

	int32 Count = 0;
	RouteGroundTiles.Reset();
	for (const FAssetData& Asset : Assets)
	{
		// The city cells (/Game/City/Cells, Tools/import-cells.py) are placed by SpawnCityCells from their list.
		if (Asset.PackagePath.ToString().StartsWith(TEXT("/Game/City/Cells")))
		{
			continue;
		}
		UStaticMesh* StaticMesh = Cast<UStaticMesh>(Asset.GetAsset());
		if (!StaticMesh)
		{
			continue;
		}
		if (Asset.PackagePath == FName(TEXT("/Game/City/Ground")))
		{
			// the square of this ground tile in local metres (x east, y north), for SpawnCityCells
			const FBox Box = StaticMesh->GetBoundingBox();
			RouteGroundTiles.Add(FBox2D(FVector2D(Box.Min.X / 100.0, -Box.Max.Y / 100.0), FVector2D(Box.Max.X / 100.0, -Box.Min.Y / 100.0)));
		}
		// All city meshes share the route's origin, so they sit at the actor's own transform.
		UStaticMeshComponent* Component = NewObject<UStaticMeshComponent>(this, MakeUniqueObjectName(this, UStaticMeshComponent::StaticClass(), Asset.AssetName), RF_Transient);
		Component->ComponentTags.Add(GeneratedTag);
		Component->SetupAttachment(SceneRoot);
		Component->SetMobility(EComponentMobility::Static);
		Component->SetStaticMesh(StaticMesh);
		Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		if (bPhotoWalls)
		{
			// The walls still carry their place in the photo atlas: show it with the roof's material.
			const int32 Photo = StaticMesh->GetMaterialIndex(TEXT("Photo"));
			const TArray<FStaticMaterial>& Slots = StaticMesh->GetStaticMaterials();
			for (int32 Slot = 0; Photo != INDEX_NONE && Slot < Slots.Num(); ++Slot)
			{
				if (Slots[Slot].MaterialSlotName.ToString().StartsWith(TEXT("Wall_")))
				{
					Component->SetMaterial(Slot, StaticMesh->GetMaterial(Photo));
				}
			}
		}
		Component->RegisterComponent();
		++Count;
	}
	return Count;
}

int32 ATrampilotRoute::SpawnCityCells()
{
	// Cells_<route>.json (Tools/import-cells.py) lists every cell of the city-wide build. Nothing of them is
	// loaded here: UTrampilotCityCells loads the cells round the camera while the game runs and shows the far
	// ground where no cell is loaded. Where the route build has its own ground tiles the cells leave theirs out.
	const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / DataFile.Replace(TEXT("Route_"), TEXT("Cells_")));
	if (!FPaths::FileExists(Path))
	{
		return 0;
	}
	FBox2D RouteBox(ForceInit);
	for (const FRouteTrack& Track : Data.Tracks)
	{
		for (const FVector& P : Track.Points)
		{
			RouteBox += FVector2D(P.X, P.Y);
		}
	}
	UTrampilotCityCells* NewCells = NewObject<UTrampilotCityCells>(this, MakeUniqueObjectName(this, UTrampilotCityCells::StaticClass(), TEXT("CityCells")), RF_Transient);
	NewCells->ComponentTags.Add(GeneratedTag);
	NewCells->LoadRadius = CellLoadRadius;
	NewCells->KeepRadius = CellKeepRadius;
	// -CellRadius=1500 -CellKeep=2000 (m)
	FParse::Value(FCommandLine::Get(), TEXT("CellRadius="), NewCells->LoadRadius);
	FParse::Value(FCommandLine::Get(), TEXT("CellKeep="), NewCells->KeepRadius);
	NewCells->KeepRadius = FMath::Max(NewCells->KeepRadius, NewCells->LoadRadius);
	const int32 Known = NewCells->Setup(Path, RouteGroundTiles, RouteBox, SceneRoot,
		SurfaceMaterial(TEXT("M_Hinterland"), FLinearColor(0.07f, 0.08f, 0.06f), 0.95f), GeneratedTag);
	if (Known == 0)
	{
		NewCells->DestroyComponent();
		return 0;
	}
	NewCells->RegisterComponent();
	CityCells = NewCells;
	return Known;
}

UMaterialInterface* ATrampilotRoute::SolidMaterial(const FLinearColor& Color, float Roughness, float Metallic)
{
	UMaterialInterface* Base = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Materials/M_Solid.M_Solid"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	if (!Base)
	{
		Base = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
	}
	if (!Base)
	{
		return nullptr;
	}
	UMaterialInstanceDynamic* Material = UMaterialInstanceDynamic::Create(Base, this);
	Material->SetVectorParameterValue(TEXT("Color"), Color);
	Material->SetScalarParameterValue(TEXT("Roughness"), Roughness);
	Material->SetScalarParameterValue(TEXT("Metallic"), Metallic);
	Materials.Add(Material);
	return Material;
}

UMaterialInterface* ATrampilotRoute::SurfaceMaterial(const TCHAR* Name, const FLinearColor& FallbackColor, float FallbackRoughness)
{
	const FString Path = FString::Printf(TEXT("/Game/Materials/%s.%s"), Name, Name);
	if (UMaterialInterface* Material = LoadObject<UMaterialInterface>(nullptr, *Path, nullptr, LOAD_NoWarn | LOAD_Quiet))
	{
		Materials.Add(Material);
		return Material;
	}
	return SolidMaterial(FallbackColor, FallbackRoughness);
}

UProceduralMeshComponent* ATrampilotRoute::AddMesh(FName Name, const FTrampilotMeshBuffers& Buffers, UMaterialInterface* Material, bool bCastShadow)
{
	if (Buffers.IsEmpty())
	{
		return nullptr;
	}
	UProceduralMeshComponent* Mesh = NewObject<UProceduralMeshComponent>(this, MakeUniqueObjectName(this, UProceduralMeshComponent::StaticClass(), Name), RF_Transient);
	Mesh->ComponentTags.Add(GeneratedTag);
	Mesh->SetupAttachment(SceneRoot);
	Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
	Mesh->SetCastShadow(bCastShadow);
	Mesh->CreateMeshSection_LinearColor(0, Buffers.Vertices, Buffers.Triangles, Buffers.Normals,
		Buffers.UV0, Buffers.UV1, TArray<FVector2D>(), TArray<FVector2D>(), Buffers.Colors, Buffers.Tangents, false, false);
	if (Material)
	{
		Mesh->SetMaterial(0, Material);
	}
	Mesh->RegisterComponent();
	return Mesh;
}

USplineComponent* ATrampilotRoute::GetTrackSpline(int32 TrackIndex) const
{
	return TrackSplines.IsValidIndex(TrackIndex) ? TrackSplines[TrackIndex].Get() : nullptr;
}

const FRouteTrack* ATrampilotRoute::GetTrack(int32 TrackIndex) const
{
	return Data.Tracks.IsValidIndex(TrackIndex) ? &Data.Tracks[TrackIndex] : nullptr;
}

int32 ATrampilotRoute::GetNumStops(int32 TrackIndex) const
{
	return StopDistances.IsValidIndex(TrackIndex) ? StopDistances[TrackIndex].Num() : 0;
}

double ATrampilotRoute::GetStopDistance(int32 TrackIndex, int32 StopIndex) const
{
	return (StopDistances.IsValidIndex(TrackIndex) && StopDistances[TrackIndex].IsValidIndex(StopIndex))
		? StopDistances[TrackIndex][StopIndex] : 0.0;
}

void ATrampilotRoute::BuildTracks()
{
	FTrampilotMeshBuffers Bed, Steel, Polished, Grooves, StopLines;
	// In the real city the rails lie directly on the photographed street, a few centimetres above it;
	// the generated city stacks kerb, road and track bed underneath them.
	const double Lower = bRealCity ? 1.5 : 0.0;
	for (const FRouteTrack& Track : Data.Tracks)
	{
		USplineComponent* Spline = NewObject<USplineComponent>(this, MakeUniqueObjectName(this, USplineComponent::StaticClass(), *FString::Printf(TEXT("Track_%s"), *Track.Id)), RF_Transient);
		Spline->ComponentTags.Add(GeneratedTag);
		Spline->SetupAttachment(SceneRoot);
		TArray<FVector> Points;
		Points.Reserve(Track.Points.Num());
		for (const FVector& P : Track.Points)
		{
			// The generated fallback city is flat; only the real city has terrain.
			Points.Add(bRealCity ? FRouteData::ToWorld(P) : FRouteData::ToWorld(FVector2D(P.X, P.Y)));
		}
		Spline->SetSplinePoints(Points, ESplineCoordinateSpace::Local, true);
		Spline->RegisterComponent();
		TrackSplines.Add(Spline);

		TArray<double>& Distances = StopDistances.AddDefaulted_GetRef();
		for (const FRouteStop& Stop : Track.Stops)
		{
			// Stops lie on a track point: take the height from the nearest one.
			int32 Nearest = 0;
			double Best = TNumericLimits<double>::Max();
			for (int32 i = 0; i < Track.Points.Num(); ++i)
			{
				const double D2 = FVector2D::DistSquared(FVector2D(Track.Points[i].X, Track.Points[i].Y), Stop.EastNorth);
				if (D2 < Best)
				{
					Best = D2;
					Nearest = i;
				}
			}
			const FVector World = Spline->GetComponentTransform().TransformPosition(
				FVector(Stop.EastNorth.X * 100.0, -Stop.EastNorth.Y * 100.0, Points.IsValidIndex(Nearest) ? Points[Nearest].Z : 0.0));
			const float Key = Spline->FindInputKeyClosestToWorldLocation(World);
			const double D = Spline->GetDistanceAlongSplineAtSplineInputKey(Key);
			Distances.Add(D);
			StopLines.AddSplineBand(*Spline, D - 12.0, D + 12.0, -TrackBedHalfWidth, TrackBedHalfWidth, ZMarking - Lower, ZMarking - Lower, 24.0);
		}

		const double Length = Spline->GetSplineLength();
		if (!bRealCity)
		{
			Bed.AddSplineBand(*Spline, 0.0, Length, -TrackBedHalfWidth, TrackBedHalfWidth, ZTrackBed, ZTrackBed, 100.0);
		}
		for (const double Side : { -1.0, 1.0 })
		{
			// Grooved rail: running head on the outside, flange groove and guard lip towards the track centre.
			const double Head0 = Side * RailInner;
			const double Head1 = Side * (RailInner + RailHeadWidth);
			const double Groove0 = Side * (RailInner - GrooveWidth);
			const double Guard0 = Side * (RailInner - GrooveWidth - GuardWidth);
			Steel.AddSplineBand(*Spline, 0.0, Length, Head0, Head1, ZRail - Lower, ZRail - Lower, 100.0);
			// the wheels keep a strip of the head bright; the rest of the rail is dull and dark
			Polished.AddSplineBand(*Spline, 0.0, Length, Side * (RailInner + 0.8), Side * (RailInner + 3.2), ZRail - Lower + 0.15, ZRail - Lower + 0.15, 100.0);
			Steel.AddSplineBand(*Spline, 0.0, Length, Guard0, Groove0, ZRail - Lower, ZRail - Lower, 100.0);
			Grooves.AddSplineBand(*Spline, 0.0, Length, Groove0, Head0, ZGroove - Lower, ZGroove - Lower, 100.0);
		}
	}
	AddMesh(TEXT("TrackBed"), Bed, SurfaceMaterial(TEXT("M_TrackBed"), FLinearColor(0.09f, 0.09f, 0.085f)), false);
	AddMesh(TEXT("Rails"), Steel, SolidMaterial(FLinearColor(0.075f, 0.068f, 0.062f), 0.62f, 0.5f), false);
	AddMesh(TEXT("RailRunningBand"), Polished, SolidMaterial(FLinearColor(0.34f, 0.35f, 0.36f), 0.34f, 0.9f), false);
	AddMesh(TEXT("RailGrooves"), Grooves, SolidMaterial(FLinearColor(0.015f, 0.014f, 0.013f), 0.9f), false);
	AddMesh(TEXT("StopLines"), StopLines, SolidMaterial(FLinearColor(0.85f, 0.85f, 0.82f), 0.7f), false);
}

void ATrampilotRoute::BuildGround()
{
	FBox2D Bounds(ForceInit);
	for (const FRouteTrack& Track : Data.Tracks)
	{
		for (const FVector& P : Track.Points)
		{
			Bounds += FVector2D(P.X, P.Y);
		}
	}
	Bounds = Bounds.ExpandBy(350.0);

	// Split into tiles so that lighting and culling do not have to treat the whole district as one triangle pair.
	constexpr double Tile = 50.0;   // m
	FTrampilotMeshBuffers Ground;
	for (double X = Bounds.Min.X; X < Bounds.Max.X; X += Tile)
	{
		for (double Y = Bounds.Min.Y; Y < Bounds.Max.Y; Y += Tile)
		{
			const double X1 = FMath::Min(X + Tile, Bounds.Max.X);
			const double Y1 = FMath::Min(Y + Tile, Bounds.Max.Y);
			Ground.AddQuad(
				FRouteData::ToWorld(FVector2D(X, Y)), FRouteData::ToWorld(FVector2D(X1, Y)),
				FRouteData::ToWorld(FVector2D(X1, Y1)), FRouteData::ToWorld(FVector2D(X, Y1)), FVector::UpVector);
		}
	}
	AddMesh(TEXT("Ground"), Ground, SurfaceMaterial(TEXT("M_Ground"), FLinearColor(0.2f, 0.2f, 0.19f)), false);
}

void ATrampilotRoute::BuildRoads()
{
	FTrampilotMeshBuffers Streets, Kerbs, Paths;
	constexpr double KerbWidth = 28.0;   // cm of kerb stone visible on each side of the carriageway
	for (const FRouteRoad& Road : Data.Roads)
	{
		const bool bPath = Road.Type == TEXT("pedestrian") || Road.Type == TEXT("service") || Road.Type == TEXT("living_street");
		const double HalfWidth = Road.Width * 50.0;
		for (int32 i = 1; i < Road.Points.Num(); ++i)
		{
			FVector P0 = FRouteData::ToWorld(Road.Points[i - 1]);
			FVector P1 = FRouteData::ToWorld(Road.Points[i]);
			const FVector Dir = (P1 - P0).GetSafeNormal2D();
			if (Dir.IsNearlyZero())
			{
				continue;
			}
			// extend each piece a little so consecutive pieces overlap at bends
			P0 -= Dir * HalfWidth * 0.5;
			P1 += Dir * HalfWidth * 0.5;
			const FVector Across(-Dir.Y, Dir.X, 0.0);
			auto AddRibbon = [&](FTrampilotMeshBuffers& Target, double Half, double Z)
			{
				const FVector Side = Across * Half;
				const FVector Up(0.0, 0.0, Z);
				Target.AddQuad(P0 - Side + Up, P1 - Side + Up, P1 + Side + Up, P0 + Side + Up, FVector::UpVector, Dir);
			};
			if (bPath)
			{
				AddRibbon(Paths, HalfWidth, ZPath);
			}
			else
			{
				AddRibbon(Kerbs, HalfWidth + KerbWidth, ZKerb);   // the carriageway covers all but the outer edge
				AddRibbon(Streets, HalfWidth, ZRoad);
			}
		}
	}
	AddMesh(TEXT("Paths"), Paths, SurfaceMaterial(TEXT("M_Paving"), FLinearColor(0.14f, 0.135f, 0.13f)), false);
	AddMesh(TEXT("Kerbs"), Kerbs, SurfaceMaterial(TEXT("M_Concrete"), FLinearColor(0.35f, 0.35f, 0.34f)), false);
	AddMesh(TEXT("Streets"), Streets, SurfaceMaterial(TEXT("M_Asphalt"), FLinearColor(0.04f, 0.04f, 0.045f)), false);
}

void ATrampilotRoute::BuildBuildings()
{
	FTrampilotMeshBuffers Walls, Roofs, Canopies;
	constexpr int32 NumTints = UE_ARRAY_COUNT(FacadeTints);

	for (int32 BuildingIndex = 0; BuildingIndex < Data.Buildings.Num(); ++BuildingIndex)
	{
		const FRouteBuilding& Building = Data.Buildings[BuildingIndex];
		TArray<FVector> Ring;
		for (const FVector2D& P : Building.Footprint)
		{
			const FVector W = FRouteData::ToWorld(P);
			if (Ring.Num() == 0 || FVector::DistSquared2D(Ring.Last(), W) > 1.0)
			{
				Ring.Add(W);
			}
		}
		if (Ring.Num() >= 2 && FVector::DistSquared2D(Ring[0], Ring.Last()) <= 1.0)
		{
			Ring.Pop();
		}
		if (Ring.Num() < 3)
		{
			continue;
		}

		double SignedArea = 0.0;
		for (int32 i = 0; i < Ring.Num(); ++i)
		{
			const FVector& A = Ring[i];
			const FVector& B = Ring[(i + 1) % Ring.Num()];
			SignedArea += A.X * B.Y - B.X * A.Y;
		}
		if (SignedArea < 0.0)
		{
			Algo::Reverse(Ring);   // counter-clockwise in X/Y, so (dy, -dx) points outwards
		}

		const double HeightM = FMath::Clamp(Building.Height, 3.0, 80.0);
		const double H = HeightM * 100.0;
		const double Floors = FMath::Clamp(FMath::RoundToDouble(HeightM / FloorHeight), 1.0, 40.0);

		// Triangulated outline, used for the roof (and the underside of canopies).
		TArray<FVector2d> Poly;
		Poly.Reserve(Ring.Num());
		for (const FVector& P : Ring)
		{
			Poly.Emplace(P.X, P.Y);
		}
		TArray<UE::Geometry::FIndex3i> Tris;
		PolygonTriangulation::TriangulateSimplePolygon<double>(Poly, Tris, false);
		auto AddCap = [&Ring, &Tris](FTrampilotMeshBuffers& Target, double Z, const FVector& Normal)
		{
			const int32 Base = Target.Vertices.Num();
			for (const FVector& P : Ring)
			{
				Target.AddVertex(P + FVector(0, 0, Z), Normal, FVector::ForwardVector);
			}
			for (const UE::Geometry::FIndex3i& T : Tris)
			{
				Target.AddTriangle(Base + T.A, Base + T.B, Base + T.C);
			}
		};

		if (Building.bCanopy)
		{
			// Slab on posts, open underneath.
			constexpr double Slab = 30.0;
			AddCap(Roofs, H, FVector::UpVector);
			AddCap(Canopies, H - Slab, -FVector::UpVector);
			const int32 PostStep = FMath::Max(1, Ring.Num() / 6);
			for (int32 i = 0; i < Ring.Num(); ++i)
			{
				const FVector A = Ring[i];
				const FVector B = Ring[(i + 1) % Ring.Num()];
				const FVector Edge = B - A;
				const FVector Out = FVector(Edge.Y, -Edge.X, 0.0).GetSafeNormal();
				Canopies.AddQuad(A + FVector(0, 0, H - Slab), B + FVector(0, 0, H - Slab), B + FVector(0, 0, H), A + FVector(0, 0, H), Out, Edge.GetSafeNormal());
				if (i % PostStep == 0)
				{
					// set the post in from the corner, towards the middle of the roof
					const FVector Prev = Ring[(i + Ring.Num() - 1) % Ring.Num()];
					const FVector Inward = ((B - A).GetSafeNormal() + (Prev - A).GetSafeNormal()).GetSafeNormal();
					Canopies.AddPrism(A + Inward * 45.0, 9.0, 8, H - Slab);
				}
			}
			continue;
		}

		// Tint in RGB; alpha carries a per-building seed for the window shader (0 = wall without windows).
		const uint32 Hash = Hash32(uint32(BuildingIndex) + 17u);
		const bool bSmall = HeightM < 5.0;   // garages, kiosks, sheds
		FLinearColor Tint = FacadeTints[Hash % (bSmall ? 5 : NumTints)];
		const float Seed = float(1 + (Hash >> 8) % 254) / 255.0f;
		FLinearColor Plain = Tint;
		Plain.A = 0.0f;
		Tint.A = bSmall ? 0.0f : Seed;

		for (int32 i = 0; i < Ring.Num(); ++i)
		{
			const FVector A = Ring[i];
			const FVector B = Ring[(i + 1) % Ring.Num()];
			const FVector Edge = B - A;
			const FVector Out = FVector(Edge.Y, -Edge.X, 0.0).GetSafeNormal();
			const double LengthM = Edge.Size2D() / 100.0;
			const bool bWindows = LengthM >= 2.2;
			const double Bays = FMath::Max(1.0, FMath::RoundToDouble(LengthM / BayWidth));
			Walls.AddWall(A, B, 0.0, H, Out, bWindows ? Tint : Plain, Bays, 0.0, Floors);
			Walls.AddWall(A, B, H, H + ParapetHeight, Out, Plain, Bays, 0.0, 0.0);
		}

		AddCap(Roofs, H, FVector::UpVector);
	}

	AddMesh(TEXT("BuildingWalls"), Walls, SurfaceMaterial(TEXT("M_Facade"), FLinearColor(0.5f, 0.48f, 0.44f)));
	AddMesh(TEXT("BuildingRoofs"), Roofs, SurfaceMaterial(TEXT("M_Roof"), FLinearColor(0.17f, 0.12f, 0.1f)));
	AddMesh(TEXT("Canopies"), Canopies, SolidMaterial(FLinearColor(0.5f, 0.51f, 0.52f), 0.5f, 0.3f));
}

void ATrampilotRoute::BuildStops()
{
	FTrampilotMeshBuffers Platforms, PlatformEdges, SafetyLines, Steel, Glass, Wood, Signs;
	const FLinearColor White(0.9f, 0.9f, 0.88f);
	for (int32 TrackIndex = 0; TrackIndex < TrackSplines.Num(); ++TrackIndex)
	{
		const USplineComponent& Spline = *TrackSplines[TrackIndex];
		const FRouteTrack& Track = Data.Tracks[TrackIndex];
		for (int32 StopIndex = 0; StopIndex < Track.Stops.Num(); ++StopIndex)
		{
			const double D = StopDistances[TrackIndex][StopIndex];
			const double Start = D - PlatformLength + 200.0;
			const double End = D + 200.0;
			if (!bRealCity)
			{
				Platforms.AddSplineBand(Spline, Start, End, PlatformInner, PlatformOuter, 0.0, PlatformHeight, 200.0, &PlatformEdges);
				// White safety line set back from the platform edge.
				SafetyLines.AddSplineBand(Spline, Start + 20.0, End - 20.0, PlatformInner + 45.0, PlatformInner + 57.0,
					PlatformHeight + 0.4, PlatformHeight + 0.4, 200.0);
			}
			else
			{
				// The real platforms are the raised pavement (12 cm), their kerb about 1.45 m from the track
				// centre at every stop here (measured in the land survey): a white line half a metre behind it.
				SafetyLines.AddSplineBand(Spline, Start + 60.0, End - 60.0, 195.0, 207.0, 12.7, 12.7, 200.0);
			}

			// Shelter: steel roof on two posts, glass back wall and a wooden bench.
			if (!bRealCity)
			{
				const FTrackFrame F(Spline, D - 1500.0);
				const double P = PlatformHeight;
				Steel.AddBox(F.Location, F.Forward, F.Right, -310.0, 310.0, 205.0, 380.0, P + 238.0, P + 250.0);
				Steel.AddBox(F.Location, F.Forward, F.Right, -300.0, -292.0, 364.0, 374.0, P, P + 238.0);
				Steel.AddBox(F.Location, F.Forward, F.Right, 292.0, 300.0, 364.0, 374.0, P, P + 238.0);
				Steel.AddBox(F.Location, F.Forward, F.Right, -4.0, 4.0, 364.0, 374.0, P, P + 238.0);
				Glass.AddBox(F.Location, F.Forward, F.Right, -292.0, 292.0, 367.0, 370.0, P + 12.0, P + 228.0);
				Wood.AddBox(F.Location, F.Forward, F.Right, -160.0, 160.0, 318.0, 356.0, P + 43.0, P + 48.0);
				Steel.AddBox(F.Location, F.Forward, F.Right, -150.0, -144.0, 330.0, 344.0, P, P + 43.0);
				Steel.AddBox(F.Location, F.Forward, F.Right, 144.0, 150.0, 330.0, 344.0, P, P + 43.0);
			}

			// Stop sign at the stopping point: pole with a blue name plate facing arriving trams.
			{
				const FTrackFrame F(Spline, D + 60.0);
				const double PoleY = PlatformOuter - 35.0;
				const double SignBase = bRealCity ? 0.0 : PlatformHeight;   // real platforms are part of the ground mesh
				Steel.AddPrism(F.Location + F.Right * PoleY + FVector(0, 0, SignBase), 4.5, 8, 330.0);
				Signs.AddBox(F.Location, F.Forward, F.Right, -2.5, 2.5, PoleY - 110.0, PoleY + 110.0, SignBase + 262.0, SignBase + 312.0);

				UTextRenderComponent* Label = NewObject<UTextRenderComponent>(this, MakeUniqueObjectName(this, UTextRenderComponent::StaticClass(), TEXT("StopLabel")), RF_Transient);
				Label->ComponentTags.Add(GeneratedTag);
				Label->SetupAttachment(SceneRoot);
				Label->SetText(FText::FromString(Track.Stops[StopIndex].Name));
				Label->SetHorizontalAlignment(EHTA_Center);
				Label->SetVerticalAlignment(EVRTA_TextCenter);
				Label->SetWorldSize(24.0f);
				Label->SetTextRenderColor(FColor::White);
				Label->SetCastShadow(false);
				Label->RegisterComponent();
				// Text is readable from the side its +X axis points to: turn it towards arriving trams,
				// just in front of the plate.
				const FVector LabelLocal = F.Location + F.Right * PoleY - F.Forward * 6.0 + FVector(0, 0, SignBase + 287.0);
				Label->SetRelativeLocationAndRotation(LabelLocal, (-F.Forward).Rotation());
			}
		}
	}
	AddMesh(TEXT("Platforms"), Platforms, SurfaceMaterial(TEXT("M_Concrete"), FLinearColor(0.5f, 0.49f, 0.47f)));
	AddMesh(TEXT("PlatformEdges"), PlatformEdges, SolidMaterial(FLinearColor(0.42f, 0.41f, 0.39f), 0.85f));
	AddMesh(TEXT("SafetyLines"), SafetyLines, SolidMaterial(White, 0.6f), false);
	AddMesh(TEXT("StopSteel"), Steel, SolidMaterial(FLinearColor(0.16f, 0.17f, 0.18f), 0.45f, 0.8f));
	AddMesh(TEXT("StopGlass"), Glass, SolidMaterial(FLinearColor(0.03f, 0.045f, 0.05f), 0.06f));
	AddMesh(TEXT("StopWood"), Wood, SolidMaterial(FLinearColor(0.32f, 0.2f, 0.11f), 0.6f));
	AddMesh(TEXT("StopSigns"), Signs, SolidMaterial(FLinearColor(0.0f, 0.13f, 0.48f), 0.5f));
}

void ATrampilotRoute::BuildRealStreet()
{
	FTrampilotMeshBuffers Masts, Wires, LampPoles, LampHeads, LampHousings, ShelterSteel, ShelterGlass, ShelterWood;
	FTrampilotMeshBuffers FountainStone[3], FountainWater, StreetIron, StreetIronDark;
	FTrampilotMeshBuffers StopBlue, StopWhite, StopGlow, StopDark, StopPoster;

	// Nearest track point (local metres), to tell what stands in the street and which way the street is.
	auto NearestTrackPoint = [this](const FVector& Local, double& OutDistance)
	{
		FVector Best = Local;
		double BestSquared = TNumericLimits<double>::Max();
		for (const FRouteTrack& Track : Data.Tracks)
		{
			for (const FVector& P : Track.Points)
			{
				const double D2 = FMath::Square(P.X - Local.X) + FMath::Square(P.Y - Local.Y);
				if (D2 < BestSquared)
				{
					BestSquared = D2;
					Best = P;
				}
			}
		}
		OutDistance = FMath::Sqrt(BestSquared);
		return Best;
	};

	// Overhead line: masts with their surveyed height, contact wires, span wires between masts and wall anchors.
	for (const FStreetData::FMast& Mast : Street.Masts)
	{
		const FVector Base = FRouteData::ToWorld(Mast.Position);
		Masts.AddPrism(Base, 11.0, 10, Mast.Height * 100.0);
		Masts.AddPrism(Base, 17.0, 10, 40.0);
	}
	for (const TArray<FVector>& Wire : Street.Wires)
	{
		for (int32 i = 1; i < Wire.Num(); ++i)
		{
			Wires.AddTube(FRouteData::ToWorld(Wire[i - 1]), FRouteData::ToWorld(Wire[i]), 0.9);
		}
	}
	for (const TPair<FVector, FVector>& Span : Street.Spans)
	{
		Wires.AddTube(FRouteData::ToWorld(Span.Key), FRouteData::ToWorld(Span.Value), 0.6);
	}

	// Street lights. Over the tracks they hang from span wires; elsewhere they stand on a pole with an arm
	// reaching towards the street. The luminaires are the street kit's (SM_Kit_SpanLamp, SM_Kit_ArmLamp, as the city
	// cells' lamps) where it is imported, else boxes.
	UStaticMesh* KitSpanLamp = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Street/Kit/SM_Kit_SpanLamp.SM_Kit_SpanLamp"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	UStaticMesh* KitArmLamp = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Street/Kit/SM_Kit_ArmLamp.SM_Kit_ArmLamp"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	if (FParse::Param(FCommandLine::Get(), TEXT("NoStreetKit")))
	{
		KitSpanLamp = KitArmLamp = nullptr;
	}
	TArray<FTransform> SpanLampKits, ArmLampKits;
	for (const FStreetData::FLamp& Lamp : Street.Lamps)
	{
		double Distance = 0.0;
		const FVector Nearest = NearestTrackPoint(Lamp.Position, Distance);
		const FVector Base = FRouteData::ToWorld(Lamp.Position);
		if (Distance < 6.5)
		{
			const FVector Head = Base + FVector(0, 0, 760.0);
			if (KitSpanLamp)
			{
				SpanLampKits.Emplace(FRotator::ZeroRotator, Head + FVector(0, 0, 40.0), FVector::OneVector);
				LampPositions.Add(Head + FVector(0, 0, -14.0));
				continue;
			}
			// the flat suspended luminaire of Zurich's tram streets: a dark grey housing, tapering to its top,
			// and the light panel set into its underside
			LampHousings.AddBox(Head, FVector::ForwardVector, FVector::RightVector, -34.0, 34.0, -19.0, 19.0, -7.0, 1.0);
			LampHousings.AddBox(Head, FVector::ForwardVector, FVector::RightVector, -26.0, 26.0, -13.0, 13.0, 1.0, 7.0);
			LampHousings.AddBox(Head, FVector::ForwardVector, FVector::RightVector, -6.0, 6.0, -6.0, 6.0, 7.0, 11.0);
			LampHeads.AddBox(Head, FVector::ForwardVector, FVector::RightVector, -30.0, 30.0, -15.0, 15.0, -9.0, -7.0);
			Wires.AddTube(Head + FVector(0, 0, 5.0), Head + FVector(0, 0, 45.0), 0.8);
			LampPositions.Add(Head + FVector(0, 0, -14.0));
			continue;
		}
		FVector ToStreet = FRouteData::ToWorld(Nearest) - Base;
		ToStreet.Z = 0.0;
		ToStreet = ToStreet.GetSafeNormal();
		if (ToStreet.IsNearlyZero())
		{
			ToStreet = FVector::ForwardVector;
		}
		const FVector Side(-ToStreet.Y, ToStreet.X, 0.0);
		LampPoles.AddPrism(Base, 7.5, 8, 800.0);
		LampPoles.AddTube(Base + FVector(0, 0, 795.0), Base + ToStreet * 150.0 + FVector(0, 0, 815.0), 3.0);
		const FVector Arm = Base + ToStreet * 150.0 + FVector(0, 0, 815.0);
		if (KitArmLamp)
		{
			ArmLampKits.Emplace(ToStreet.Rotation(), Arm, FVector::OneVector);
		}
		else
		{
			LampHousings.AddBox(Arm, ToStreet, Side, -10.0, 55.0, -14.0, 14.0, -6.0, 4.0);
			LampHousings.AddBox(Arm, ToStreet, Side, -4.0, 48.0, -9.0, 9.0, 4.0, 8.0);
			LampHeads.AddBox(Arm, ToStreet, Side, -6.0, 51.0, -11.0, 11.0, -8.0, -6.0);
		}
		LampPositions.Add(Base + ToStreet * 172.0 + FVector(0, 0, 802.0));
	}

	// Stop shelters at their surveyed outline: roof on posts, glass wall on the side away from the track, bench.
	for (const FStreetData::FShelter& Shelter : Street.Shelters)
	{
		const double Angle = FMath::DegreesToRadians(Shelter.DirectionDeg);
		const FVector Along(FMath::Cos(Angle), -FMath::Sin(Angle), 0.0);   // local north is world -Y
		FVector Back(-Along.Y, Along.X, 0.0);
		double Distance = 0.0;
		const FVector Origin = FRouteData::ToWorld(Shelter.Position);
		const FVector ToTrack = FRouteData::ToWorld(NearestTrackPoint(Shelter.Position, Distance)) - Origin;
		if ((Back | ToTrack) > 0.0)
		{
			Back = -Back;
		}
		const double L = Shelter.Length * 50.0;
		const double W = FMath::Clamp(Shelter.Width, 1.2, 2.6) * 50.0;
		// the roof reaches towards the track, but stays clear of the tram
		const double RoofFront = FMath::Min(W + 15.0, FMath::Max(W * 0.5, Distance * 100.0 - 185.0));
		ShelterSteel.AddBox(Origin, Along, Back, -L - 10.0, L + 10.0, -RoofFront, W + 5.0, 238.0, 250.0);
		for (const double X : { -L + 4.0, 0.0, L - 4.0 })
		{
			ShelterSteel.AddBox(Origin, Along, Back, X - 4.0, X + 4.0, W - 8.0, W, 0.0, 238.0);
		}
		ShelterGlass.AddBox(Origin, Along, Back, -L + 8.0, L - 8.0, W - 5.0, W - 2.0, 12.0, 228.0);
		// the light strip under the roof that lights the waiting area at night (VBZ shelters)
		StopGlow.AddBox(Origin, Along, Back, -L + 25.0, L - 25.0, W * 0.2 - 5.0, W * 0.2 + 5.0, 235.5, 238.0);
		const double Bench = FMath::Min(L - 40.0, 160.0);
		if (Bench > 40.0 && Street.Seats.Num() == 0)
		{
			ShelterWood.AddBox(Origin, Along, Back, -Bench, Bench, W - 50.0, W - 14.0, 43.0, 48.0);
			ShelterSteel.AddBox(Origin, Along, Back, -Bench + 10.0, -Bench + 16.0, W - 40.0, W - 24.0, 0.0, 43.0);
			ShelterSteel.AddBox(Origin, Along, Back, Bench - 16.0, Bench - 10.0, W - 40.0, W - 24.0, 0.0, 43.0);
		}
		// the stop sign on its post at the platform edge
		ShelterSteel.AddPrism(Origin + Along * (L + 190.0) + Back * (-W - 5.0), 3.5, 8, 290.0);
		StopWhite.AddBox(Origin, Along, Back, L + 188.5, L + 191.5, -W - 35.0, -W + 25.0, 232.0, 290.0);
		StopBlue.AddBox(Origin, Along, Back, L + 188.0, L + 192.0, -W - 35.0, -W + 25.0, 272.0, 290.0);
		if (!Street.HasFurniture())
		{
			// no survey of the stop: a ticket machine, a litter bin and a poster case where they usually are
			ShelterSteel.AddBox(Origin, Along, Back, L + 55.0, L + 125.0, W - 50.0, W, 0.0, 8.0);
			StopBlue.AddBox(Origin, Along, Back, L + 58.0, L + 122.0, W - 47.0, W - 2.0, 8.0, 178.0);
			StopGlow.AddBox(Origin, Along, Back, L + 68.0, L + 112.0, W - 48.5, W - 47.0, 112.0, 148.0);
			ShelterSteel.AddBox(Origin, Along, Back, -L - 75.0, -L - 38.0, W - 38.0, W - 2.0, 0.0, 88.0);
			ShelterSteel.AddBox(Origin, Along, Back, -L + 2.0, -L + 12.0, -W + 20.0, W - 8.0, 30.0, 222.0);
			StopGlow.AddBox(Origin, Along, Back, -L + 1.0, -L + 13.0, -W + 26.0, W - 14.0, 38.0, 214.0);
		}
	}

	// What VBZ surveyed at the stops, each piece where and how it really stands.
	auto Frame = [&](const FStreetData::FFurniture& Item, FVector& Origin, FVector& Along, FVector& Back)
	{
		const double Angle = FMath::DegreesToRadians(Item.DirectionDeg);
		Along = FVector(FMath::Cos(Angle), -FMath::Sin(Angle), 0.0);      // local north is world -Y
		Back = FVector(-Along.Y, Along.X, 0.0);
		Origin = FRouteData::ToWorld(Item.Position);
		double Distance = 0.0;
		const FVector ToTrack = FRouteData::ToWorld(NearestTrackPoint(Item.Position, Distance)) - Origin;
		if ((Back | ToTrack) > 0.0)
		{
			Back = -Back;                                                  // the front looks at the track
		}
	};
	{
		FVector Origin, Along, Back;
		for (const FStreetData::FFurniture& Seat : Street.Seats)
		{
			// a bench of wooden slats on two steel feet
			Frame(Seat, Origin, Along, Back);
			const double Half = Seat.Extra * 50.0;
			for (const double Slat : { -17.0, -5.5, 6.0 })
			{
				ShelterWood.AddBox(Origin, Along, Back, -Half, Half, Slat, Slat + 10.0, 43.0, 47.0);
			}
			ShelterWood.AddBox(Origin, Along, Back, -Half, Half, 17.0, 20.0, 58.0, 82.0);
			for (const double Foot : { -Half + 14.0, Half - 20.0 })
			{
				ShelterSteel.AddBox(Origin, Along, Back, Foot, Foot + 6.0, -14.0, 18.0, 0.0, 43.0);
				ShelterSteel.AddBox(Origin, Along, Back, Foot, Foot + 6.0, 16.0, 20.0, 43.0, 82.0);
			}
		}
		for (const FStreetData::FFurniture& Bin : Street.Bins)
		{
			// the city's litter bin: a grey steel body with a dark hood and a slot
			Frame(Bin, Origin, Along, Back);
			ShelterSteel.AddBox(Origin, Along, Back, -22.0, 22.0, -17.0, 17.0, 0.0, 78.0);
			StopDark.AddBox(Origin, Along, Back, -24.0, 24.0, -19.0, 19.0, 78.0, 104.0);
			StopDark.AddBox(Origin, Along, Back, -16.0, 16.0, -19.5, -17.0, 58.0, 72.0);
		}
		for (const FStreetData::FFurniture& Poster : Street.Posters)
		{
			// a lit poster case on a foot, seen from both sides
			Frame(Poster, Origin, Along, Back);
			ShelterSteel.AddBox(Origin, Along, Back, -64.0, 64.0, -7.0, 7.0, 28.0, 222.0);
			ShelterSteel.AddBox(Origin, Along, Back, -45.0, 45.0, -5.0, 5.0, 0.0, 28.0);
			StopGlow.AddBox(Origin, Along, Back, -58.0, 58.0, -8.0, 8.0, 36.0, 214.0);
			// the posters themselves, on both faces, with texture coordinates 0..1 (M_PosterCase draws them)
			for (const double Side : { -8.3, 8.3 })
			{
				const FVector N = Back * (Side > 0.0 ? 1.0 : -1.0);
				auto P = [&](double X, double Z) { return Origin + Along * X + Back * Side + FVector(0.0, 0.0, Z); };
				const double U0 = Side > 0.0 ? 1.0 : 0.0, U1 = 1.0 - U0;     // not mirrored on the back face
				const int32 A = StopPoster.AddVertex(P(-56.0, 38.0), N, Along, FLinearColor::White, FVector2D::ZeroVector, FVector2D(U0, 1.0));
				const int32 B = StopPoster.AddVertex(P(56.0, 38.0), N, Along, FLinearColor::White, FVector2D::ZeroVector, FVector2D(U1, 1.0));
				const int32 C = StopPoster.AddVertex(P(56.0, 212.0), N, Along, FLinearColor::White, FVector2D::ZeroVector, FVector2D(U1, 0.0));
				const int32 D = StopPoster.AddVertex(P(-56.0, 212.0), N, Along, FLinearColor::White, FVector2D::ZeroVector, FVector2D(U0, 0.0));
				StopPoster.AddTriangle(A, B, C);
				StopPoster.AddTriangle(A, C, D);
			}
		}
		for (const FStreetData::FFurniture& Ticket : Street.Tickets)
		{
			// the blue ticket machine with its screen
			Frame(Ticket, Origin, Along, Back);
			ShelterSteel.AddBox(Origin, Along, Back, -36.0, 36.0, -26.0, 26.0, 0.0, 8.0);
			StopBlue.AddBox(Origin, Along, Back, -33.0, 33.0, -23.0, 23.0, 8.0, 178.0);
			StopGlow.AddBox(Origin, Along, Back, -22.0, 22.0, -24.5, -23.0, 112.0, 148.0);
			StopDark.AddBox(Origin, Along, Back, -22.0, 22.0, -24.5, -23.0, 70.0, 100.0);
		}
		for (const FStreetData::FFurniture& Display : Street.Displays)
		{
			// next departures: a dark screen with glowing lines, on a post or under the shelter's roof
			Frame(Display, Origin, Along, Back);
			const double Low = Display.Extra > 0.5 ? 205.0 : 250.0;
			if (Display.Extra < 0.5)
			{
				ShelterSteel.AddPrism(Origin, 4.5, 8, Low + 40.0);
			}
			StopDark.AddBox(Origin, Along, Back, -55.0, 55.0, -5.0, 5.0, Low, Low + 32.0);
			// the lines on both faces: line, destination and minutes, kept up to date by UpdateDepartures
			for (const double Side : { -1.0, 1.0 })
			{
				UTextRenderComponent* Text = NewObject<UTextRenderComponent>(this, MakeUniqueObjectName(this, UTextRenderComponent::StaticClass(), TEXT("Departures")), RF_Transient);
				Text->ComponentTags.Add(GeneratedTag);
				Text->SetupAttachment(SceneRoot);
				Text->SetWorldLocationAndRotation(Origin + Back * Side * 5.8 + FVector(0.0, 0.0, Low + 16.0), (Back * Side).Rotation());
				Text->SetHorizontalAlignment(EHTA_Center);
				Text->SetVerticalAlignment(EVRTA_TextCenter);
				Text->SetWorldSize(6.2f);
				Text->SetTextRenderColor(FColor(255, 196, 70));         // the amber of the VBZ displays
				Text->SetCastShadow(false);
				if (UMaterialInterface* Unlit = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/EngineMaterials/UnlitText.UnlitText")))
				{
					Text->SetTextMaterial(Unlit);
				}
				Text->RegisterComponent();
				DepartureTexts.Add(Text);
				DepartureSeeds.Add(Hash32(uint32(DepartureTexts.Num()) * 2654435761u));
			}
		}
	}

	// Street name plates: blue with white letters, two on a grey post at a corner of the junction, each turned
	// along its street and readable from both ends of it.
	{
		TSet<FVector> Posts;
		for (const FStreetData::FStreetSign& Sign : Street.StreetSigns)
		{
			const FVector Foot = FRouteData::ToWorld(Sign.Position);
			const int32 OnPost = Posts.Contains(Foot) ? 1 : 0;
			if (!OnPost)
			{
				Posts.Add(Foot);
				ShelterSteel.AddPrism(Foot, 3.5, 8, 300.0);
			}
			const double Angle = FMath::DegreesToRadians(Sign.DirectionDeg);
			const FVector Along(FMath::Cos(Angle), -FMath::Sin(Angle), 0.0);      // local north is world -Y
			const FVector Across(-Along.Y, Along.X, 0.0);
			const double Z = 262.0 - OnPost * 26.0;
			const double Half = FMath::Clamp(Sign.Name.Len() * 5.2 + 8.0, 40.0, 75.0);
			StopBlue.AddBox(Foot, Along, Across, -Half, Half, -1.5, 1.5, Z, Z + 21.0);
			for (const double Side : { -1.0, 1.0 })
			{
				UTextRenderComponent* Text = NewObject<UTextRenderComponent>(this, MakeUniqueObjectName(this, UTextRenderComponent::StaticClass(), TEXT("StreetName")), RF_Transient);
				Text->ComponentTags.Add(GeneratedTag);
				Text->SetupAttachment(SceneRoot);
				Text->SetText(FText::FromString(Sign.Name));
				Text->SetHorizontalAlignment(EHTA_Center);
				Text->SetVerticalAlignment(EVRTA_TextCenter);
				Text->SetWorldSize(14.0f);
				Text->SetTextRenderColor(FColor::White);
				const FVector Face = Across * Side;
				Text->SetWorldLocationAndRotation(Foot + Face * 1.7 + FVector(0.0, 0.0, Z + 10.5), Face.Rotation());
				Text->SetCastShadow(false);
				Text->RegisterComponent();
			}
		}
	}

	// House numbers: small blue enamel plates with white digits beside the doors.
	for (const FStreetData::FStreetSign& Number : Street.HouseNumbers)
	{
		const double Angle = FMath::DegreesToRadians(Number.DirectionDeg);
		const FVector Out(FMath::Cos(Angle), -FMath::Sin(Angle), 0.0);       // local north is world -Y
		const FVector Along(-Out.Y, Out.X, 0.0);
		const FVector At = FRouteData::ToWorld(Number.Position);
		const double Half = 9.0 + Number.Name.Len() * 3.0;
		StopBlue.AddBox(At, Along, Out, -Half, Half, 0.0, 1.0, -9.0, 9.0);
		UTextRenderComponent* Text = NewObject<UTextRenderComponent>(this, MakeUniqueObjectName(this, UTextRenderComponent::StaticClass(), TEXT("HouseNumber")), RF_Transient);
		Text->ComponentTags.Add(GeneratedTag);
		Text->SetupAttachment(SceneRoot);
		Text->SetText(FText::FromString(Number.Name));
		Text->SetHorizontalAlignment(EHTA_Center);
		Text->SetVerticalAlignment(EVRTA_TextCenter);
		Text->SetWorldSize(13.0f);
		Text->SetTextRenderColor(FColor::White);
		Text->SetWorldLocationAndRotation(At + Out * 1.3, Out.Rotation());
		Text->SetCastShadow(false);
		Text->RegisterComponent();
	}

	// Shop names in plain letters on the fascias over the shop windows, dark or light so they stand out.
	for (int32 Index = 0; Index < Street.ShopSigns.Num(); ++Index)
	{
		const FStreetData::FStreetSign& Sign = Street.ShopSigns[Index];
		const double Angle = FMath::DegreesToRadians(Sign.DirectionDeg);
		const FVector Out(FMath::Cos(Angle), -FMath::Sin(Angle), 0.0);
		UTextRenderComponent* Text = NewObject<UTextRenderComponent>(this, MakeUniqueObjectName(this, UTextRenderComponent::StaticClass(), TEXT("ShopName")), RF_Transient);
		Text->ComponentTags.Add(GeneratedTag);
		Text->SetupAttachment(SceneRoot);
		Text->SetText(FText::FromString(Sign.Name));
		Text->SetHorizontalAlignment(EHTA_Center);
		Text->SetVerticalAlignment(EVRTA_TextCenter);
		Text->SetWorldSize(FMath::Clamp(240.0f / FMath::Max(Sign.Name.Len(), 1), 18.0f, 32.0f));
		static const FColor Inks[] = { FColor(20, 20, 22), FColor(245, 244, 238), FColor(150, 20, 20), FColor(20, 50, 110) };
		Text->SetTextRenderColor(Inks[Hash32(uint32(Index) * 2654435761u) % UE_ARRAY_COUNT(Inks)]);
		Text->SetWorldLocationAndRotation(FRouteData::ToWorld(Sign.Position) + Out * 2.0, Out.Rotation());
		Text->SetCastShadow(false);
		Text->RegisterComponent();
	}

	// Drain gratings in the gutters and manhole covers: cast iron lying in the asphalt.
	for (const FStreetData::FFurniture& Grating : Street.Gratings)
	{
		const double Angle = FMath::DegreesToRadians(Grating.DirectionDeg);
		const FVector Along(FMath::Cos(Angle), -FMath::Sin(Angle), 0.0);
		const FVector Across(-Along.Y, Along.X, 0.0);
		const FVector Origin = FRouteData::ToWorld(Grating.Position) + FVector(0.0, 0.0, 2.5);   // the road surface lies a little above the sampled ground
		StreetIron.AddBox(Origin, Along, Across, -27.0, 27.0, -17.0, 17.0, 0.0, 1.2);
		for (int32 Slot = 0; Slot < 7; ++Slot)
		{
			const double X = -21.0 + Slot * 7.0;
			StreetIronDark.AddBox(Origin, Along, Across, X - 2.0, X + 2.0, -13.0, 13.0, 1.2, 1.25);
		}
	}
	for (const FStreetData::FFurniture& Manhole : Street.Manholes)
	{
		const FVector Origin = FRouteData::ToWorld(Manhole.Position) + FVector(0.0, 0.0, 2.5);
		StreetIron.AddFrustum(Origin, 33.0, 32.0, 0.0, 1.0, 20);
		StreetIron.AddRing(Origin, 0.0, 32.0, 1.0, 20);
		for (const double Radius : { 8.0, 16.0, 24.0 })
		{
			StreetIronDark.AddRing(Origin, Radius, Radius + 1.5, 1.05, 20);
		}
	}

	// The public fountains, each in the shape of its design and the stone of its trough.
	for (const FStreetData::FFountain& Fountain : Street.Fountains)
	{
		FVector Origin, Along, Back;
		Frame(FStreetData::FFurniture{ Fountain.Position, Fountain.DirectionDeg, 0.0 }, Origin, Along, Back);
		FTrampilotMeshBuffers& Stone = FountainStone[FMath::Clamp(Fountain.Stone, 0, 2)];
		FTrampilotMeshBuffers& Bronze = FountainStone[2];
		switch (Fountain.Shape)
		{
		case 0:
			// a wide stone bowl on a short foot, a bronze swan neck bending over it (Limmatplatz)
			Stone.AddFrustum(Origin, 30.0, 24.0, 0.0, 30.0, 16);
			Stone.AddFrustum(Origin, 26.0, 66.0, 30.0, 92.0, 24);
			Stone.AddRing(Origin, 58.0, 66.0, 92.0, 24);
			Stone.AddFrustum(Origin, 40.0, 58.0, 70.0, 92.0, 24, true);
			FountainWater.AddRing(Origin, 0.0, 52.0, 84.0, 24);
			Bronze.AddPrism(Origin - Back * 74.0, 5.0, 8, 140.0);
			Bronze.AddTube(Origin - Back * 74.0 + FVector(0, 0, 140.0), Origin - Back * 40.0 + FVector(0, 0, 150.0), 3.5);
			Bronze.AddTube(Origin - Back * 40.0 + FVector(0, 0, 150.0), Origin - Back * 18.0 + FVector(0, 0, 122.0), 3.0);
			break;
		case 1:
			// a conical stone pot with a short bronze spout (Escher-Wyss-Platz)
			Stone.AddFrustum(Origin, 30.0, 40.0, 0.0, 84.0, 20);
			Stone.AddRing(Origin, 34.0, 40.0, 84.0, 20);
			Stone.AddFrustum(Origin, 30.0, 34.0, 60.0, 84.0, 20, true);
			FountainWater.AddRing(Origin, 0.0, 33.0, 76.0, 20);
			Bronze.AddTube(Origin - Back * 30.0 + FVector(0, 0, 84.0), Origin - Back * 20.0 + FVector(0, 0, 100.0), 2.5);
			break;
		case 2:
			// the bronze emergency-water fountain: a column with a slanting cup on top and a low drinking bowl
			Bronze.AddFrustum(Origin, 19.0, 18.0, 0.0, 88.0, 16);
			Bronze.AddFrustum(Origin, 18.0, 23.0, 88.0, 108.0, 16);
			Bronze.AddRing(Origin, 17.0, 23.0, 108.0, 16);
			FountainWater.AddRing(Origin, 0.0, 17.0, 100.0, 16);
			Bronze.AddBox(Origin, Along, Back, -14.0, 14.0, -44.0, -18.0, 36.0, 44.0);
			break;
		default:
		{
			// a trough with a column and a spout at one end
			const double L = 90.0, W = 40.0, H = 72.0, T = 10.0;
			Stone.AddBox(Origin, Along, Back, -L, L, -W, -W + T, 0.0, H);
			Stone.AddBox(Origin, Along, Back, -L, L, W - T, W, 0.0, H);
			Stone.AddBox(Origin, Along, Back, -L, -L + T, -W + T, W - T, 0.0, H);
			Stone.AddBox(Origin, Along, Back, L - T, L, -W + T, W - T, 0.0, H);
			Stone.AddBox(Origin, Along, Back, -L + T, L - T, -W + T, W - T, 0.0, 20.0);
			FountainWater.AddBox(Origin, Along, Back, -L + T, L - T, -W + T, W - T, 20.0, H - 8.0);
			Stone.AddBox(Origin, Along, Back, L + 2.0, L + 32.0, -15.0, 15.0, 0.0, 165.0);
			Stone.AddBox(Origin, Along, Back, L - 2.0, L + 36.0, -19.0, 19.0, 165.0, 178.0);
			Bronze.AddTube(Origin + Along * (L + 2.0) + FVector(0, 0, 120.0), Origin + Along * (L - 28.0) + FVector(0, 0, 112.0), 2.5);
			break;
		}
		}
	}

	// Raised pavements: slabs a step above the ground, with a granite kerb stone where they meet a carriageway.
	if (Street.PavementTriangles.Num() > 0 && !FParse::Param(FCommandLine::Get(), TEXT("NoPavement")))
	{
		FTrampilotMeshBuffers Slabs, Kerbs;
		const double Lift = Street.PavementLift * 100.0;
		const FVector Up = FVector::UpVector;
		for (const FVector& Vertex : Street.PavementVertices)
		{
			Slabs.AddVertex(FRouteData::ToWorld(Vertex) + FVector(0.0, 0.0, Lift), Up, FVector::ForwardVector);
		}
		for (int32 Index = 0; Index + 2 < Street.PavementTriangles.Num(); Index += 3)
		{
			Slabs.AddTriangle(Street.PavementTriangles[Index], Street.PavementTriangles[Index + 1], Street.PavementTriangles[Index + 2]);
		}
		for (const FStreetData::FPavementEdge& Edge : Street.PavementEdges)
		{
			const FVector A = FRouteData::ToWorld(Edge.A), B = FRouteData::ToWorld(Edge.B);
			const FVector Out(Edge.Out.X, -Edge.Out.Y, 0.0);       // local north is world -Y
			const FVector Along = (B - A).GetSafeNormal();
			const double Top = Lift + (Edge.bKerb ? 0.8 : 0.0);
			const FVector Low(0.0, 0.0, -3.0), High(0.0, 0.0, Top);
			Kerbs.AddQuad(A + Low, B + Low, B + High, A + High, Out, Along);
			if (Edge.bKerb)
			{
				// the stone's top, 14 cm wide
				Kerbs.AddQuad(A + High, B + High, B + High - Out * 14.0, A + High - Out * 14.0, Up, Along);
			}
		}
		// The slabs take the ground's own material with "pavement" as the cover everywhere.
		UMaterialInterface* SlabMaterial = SurfaceMaterial(TEXT("M_GroundClean"), FLinearColor(0.2f, 0.2f, 0.2f));
		if (UMaterialInstanceDynamic* Dynamic = UMaterialInstanceDynamic::Create(SlabMaterial, this))
		{
			UTexture2D* Cover = UTexture2D::CreateTransient(4, 4, PF_B8G8R8A8);
			if (Cover && Cover->GetPlatformData())
			{
				Cover->SRGB = false;
				FColor* Pixels = static_cast<FColor*>(Cover->GetPlatformData()->Mips[0].BulkData.Lock(LOCK_READ_WRITE));
				for (int32 Index = 0; Index < 16; ++Index)
				{
					Pixels[Index] = FColor(0, 255, 0, 255);
				}
				Cover->GetPlatformData()->Mips[0].BulkData.Unlock();
				Cover->UpdateResource();
				Dynamic->SetTextureParameterValue(TEXT("Texture"), Cover);
				SlabMaterial = Dynamic;
			}
		}
		AddMesh(TEXT("Pavements"), Slabs, SlabMaterial, false);
		AddMesh(TEXT("KerbStones"), Kerbs, SolidMaterial(FLinearColor(0.42f, 0.41f, 0.39f), 0.8f), false);
	}

	// Lane lines, centre lines and stop lines: white paint, a little worn.
	FTrampilotMeshBuffers Paint;
	for (const FStreetData::FMarking& Marking : Street.Markings)
	{
		const FVector A = FRouteData::ToWorld(Marking.A), B = FRouteData::ToWorld(Marking.B);
		const FVector Along = (B - A).GetSafeNormal();
		const FVector Side = FVector(-Along.Y, Along.X, 0.0).GetSafeNormal() * Marking.Width * 50.0;
		const FVector Lift(0.0, 0.0, 0.9);
		Paint.AddQuad(A - Side + Lift, B - Side + Lift, B + Side + Lift, A + Side + Lift, FVector::UpVector, Along);
	}
	// worn paint (M_RoadPaint, Tools/setup-graphics.py) in the colour of each kind of marking
	auto RoadPaint = [this](const FLinearColor& Colour, float Roughness) -> UMaterialInterface*
	{
		if (UMaterialInterface* Base = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Materials/M_RoadPaint.M_RoadPaint"), nullptr, LOAD_NoWarn | LOAD_Quiet))
		{
			UMaterialInstanceDynamic* Instance = UMaterialInstanceDynamic::Create(Base, this);
			Instance->SetVectorParameterValue(TEXT("Color"), Colour);
			Materials.Add(Instance);
			return Instance;
		}
		return SolidMaterial(Colour, Roughness);
	};
	AddMesh(TEXT("RoadMarkings"), Paint, RoadPaint(FLinearColor(0.62f, 0.62f, 0.60f), 0.7f), false);

	// Zebra crossings: yellow bars side by side across the carriageway, as painted in Switzerland.
	FTrampilotMeshBuffers Zebra;
	for (const FStreetData::FCrossing& Crossing : Street.Crossings)
	{
		const double Angle = FMath::DegreesToRadians(Crossing.DirectionDeg);
		const FVector Along(FMath::Cos(Angle), -FMath::Sin(Angle), 0.0);   // local north is world -Y
		const FVector Across(Along.Y, -Along.X, 0.0);                     // the survey's "left" of the direction
		const FVector Origin = FRouteData::ToWorld(Crossing.Position);
		// the data's first reach is towards -across (right of the direction), the second towards +across
		for (double Offset = -Crossing.Right * 100.0 + 30.0; Offset + 50.0 <= Crossing.Left * 100.0 - 20.0; Offset += 100.0)
		{
			Zebra.AddBox(Origin, Along, Across, -200.0, 200.0, Offset, Offset + 50.0, 0.4, 1.2);
		}
	}
	AddMesh(TEXT("Zebra"), Zebra, RoadPaint(FLinearColor(0.60f, 0.45f, 0.035f), 0.75f), false);

	AddMesh(TEXT("Masts"), Masts, SolidMaterial(FLinearColor(0.2f, 0.23f, 0.22f), 0.55f, 0.7f));
	AddMesh(TEXT("ContactWires"), Wires, SolidMaterial(FLinearColor(0.07f, 0.06f, 0.055f), 0.5f, 0.6f), false);
	AddMesh(TEXT("LampPoles"), LampPoles, SolidMaterial(FLinearColor(0.3f, 0.31f, 0.32f), 0.5f, 0.7f));
	UMaterialInterface* LampHead = SolidMaterial(FLinearColor(0.70f, 0.70f, 0.68f), 0.25f, 0.0f);     // the light panel
	LampHeadMaterial = Cast<UMaterialInstanceDynamic>(LampHead);
	AddMesh(TEXT("LampHeads"), LampHeads, LampHead);
	for (const TPair<UStaticMesh*, TArray<FTransform>*>& Kit : { TPair<UStaticMesh*, TArray<FTransform>*>(KitSpanLamp, &SpanLampKits),
			TPair<UStaticMesh*, TArray<FTransform>*>(KitArmLamp, &ArmLampKits) })
	{
		if (!Kit.Key || Kit.Value->Num() == 0)
		{
			continue;
		}
		UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(this,
			MakeUniqueObjectName(this, UInstancedStaticMeshComponent::StaticClass(), TEXT("StreetLamps")), RF_Transient);
		Instances->ComponentTags.Add(GeneratedTag);
		Instances->SetupAttachment(SceneRoot);
		Instances->SetStaticMesh(Kit.Key);
		const int32 Lens = Kit.Key->GetMaterialIndex(FName(TEXT("LampLens")));
		if (Lens != INDEX_NONE)
		{
			Instances->SetMaterial(Lens, LampHead);         // glows at night (SetNight)
		}
		Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Instances->SetCastShadow(false);
		Instances->RegisterComponent();
		Instances->AddInstances(*Kit.Value, false);
	}
	AddMesh(TEXT("LampHousings"), LampHousings, SolidMaterial(FLinearColor(0.11f, 0.115f, 0.12f), 0.55f, 0.3f));
	if (CityCells)
	{
		// traffic lights' lit lamps, the same by day and night
		auto SignalLamp = [this](const FLinearColor& Color)
		{
			UMaterialInterface* Lamp = SolidMaterial(Color * 0.3f, 0.3f);
			if (UMaterialInstanceDynamic* Dynamic = Cast<UMaterialInstanceDynamic>(Lamp))
			{
				Dynamic->SetVectorParameterValue(TEXT("Emissive"), Color);
				Dynamic->SetScalarParameterValue(TEXT("EmissiveStrength"), 10.0f);
			}
			return Lamp;
		};
		CityCells->SetLampMaterials(SolidMaterial(FLinearColor(0.3f, 0.31f, 0.32f), 0.5f, 0.7f), LampHead,
			SurfaceMaterial(TEXT("M_ShelterGlass"), FLinearColor(0.03f, 0.045f, 0.05f), 0.06f),
			SolidMaterial(FLinearColor(0.42f, 0.40f, 0.35f), 0.8f), SolidMaterial(FLinearColor(0.10f, 0.105f, 0.11f), 0.55f),
			SolidMaterial(FLinearColor(0.015f, 0.025f, 0.03f), 0.03f),
			SolidMaterial(FLinearColor(0.75f, 0.75f, 0.72f), 0.6f), SolidMaterial(FLinearColor(0.04f, 0.16f, 0.55f), 0.6f),
			SolidMaterial(FLinearColor(0.85f, 0.62f, 0.05f), 0.6f),
			SolidMaterial(FLinearColor(0.42f, 0.42f, 0.40f), 0.75f),
			SolidMaterial(FLinearColor(0.55f, 0.04f, 0.03f), 0.45f),
			SignalLamp(FLinearColor(1.0f, 0.05f, 0.02f)), SignalLamp(FLinearColor(0.05f, 1.0f, 0.35f)));
	}

	// A dozen real lights serve all the lamps: SetNight moves them to the lamps nearest to the viewer. The
	// nearest few cast shadows, so that the tram's roof keeps their light out of the cab.
	for (int32 Index = 0; Index < NumLampLights && LampPositions.Num() > 0; ++Index)
	{
		USpotLightComponent* Light = NewObject<USpotLightComponent>(this, MakeUniqueObjectName(this, USpotLightComponent::StaticClass(), TEXT("LampLight")), RF_Transient);
		Light->ComponentTags.Add(GeneratedTag);
		Light->SetupAttachment(SceneRoot);
		Light->SetMobility(EComponentMobility::Movable);
		Light->SetRelativeRotation(FRotator(-90.0, 0.0, 0.0));
		Light->SetIntensityUnits(ELightUnits::Candelas);
		Light->SetIntensity(0.0f);
		Light->SetOuterConeAngle(74.0f);
		Light->SetInnerConeAngle(40.0f);
		Light->SetAttenuationRadius(1800.0f);
		Light->SetUseTemperature(true);
		Light->SetTemperature(3700.0f);
		Light->SetCastShadows(Index < NumShadowedLampLights);
		Light->SetVisibility(false);
		Light->RegisterComponent();
		LampLights.Add(Light);
	}
	AddMesh(TEXT("ShelterSteel"), ShelterSteel, SolidMaterial(FLinearColor(0.16f, 0.17f, 0.18f), 0.45f, 0.8f));
	AddMesh(TEXT("ShelterGlass"), ShelterGlass, SurfaceMaterial(TEXT("M_ShelterGlass"), FLinearColor(0.03f, 0.045f, 0.05f), 0.06f));   // clear, Tools/setup-graphics.py
	AddMesh(TEXT("ShelterWood"), ShelterWood, SolidMaterial(FLinearColor(0.32f, 0.2f, 0.11f), 0.6f));
	AddMesh(TEXT("StreetIron"), StreetIron, SolidMaterial(FLinearColor(0.045f, 0.043f, 0.04f), 0.5f, 0.6f));
	AddMesh(TEXT("StreetIronDark"), StreetIronDark, SolidMaterial(FLinearColor(0.012f, 0.012f, 0.012f), 0.8f));
	AddMesh(TEXT("FountainGranite"), FountainStone[0], SolidMaterial(FLinearColor(0.10f, 0.105f, 0.11f), 0.55f));
	AddMesh(TEXT("FountainLightStone"), FountainStone[1], SolidMaterial(FLinearColor(0.42f, 0.40f, 0.35f), 0.8f));
	AddMesh(TEXT("FountainBronze"), FountainStone[2], SolidMaterial(FLinearColor(0.20f, 0.13f, 0.06f), 0.4f, 0.9f));
	AddMesh(TEXT("FountainWater"), FountainWater, SolidMaterial(FLinearColor(0.015f, 0.025f, 0.03f), 0.03f));
	AddMesh(TEXT("StopBlue"), StopBlue, SolidMaterial(FLinearColor(0.02f, 0.13f, 0.36f), 0.4f));
	AddMesh(TEXT("StopWhite"), StopWhite, SolidMaterial(FLinearColor(0.80f, 0.80f, 0.78f), 0.5f));
	AddMesh(TEXT("StopDark"), StopDark, SolidMaterial(FLinearColor(0.03f, 0.032f, 0.035f), 0.5f));
	{
		// screens and poster cases glow a little, so they read at night
		UMaterialInterface* Glow = SolidMaterial(FLinearColor(0.55f, 0.57f, 0.60f), 0.3f);
		if (UMaterialInstanceDynamic* Dynamic = Cast<UMaterialInstanceDynamic>(Glow))
		{
			Dynamic->SetVectorParameterValue(TEXT("Emissive"), FLinearColor(0.75f, 0.80f, 0.90f));
			Dynamic->SetScalarParameterValue(TEXT("EmissiveStrength"), 1.2f);
		}
		AddMesh(TEXT("StopGlow"), StopGlow, Glow, false);
		// generic posters (colour field, picture, text block; no real advertising), lit like the case
		AddMesh(TEXT("StopPoster"), StopPoster, SurfaceMaterial(TEXT("M_PosterCase"), FLinearColor(0.55f, 0.57f, 0.60f), 0.3f), false);
	}

	// Parked bicycles: instances of SM_Bicycle (Tools/build-street-life.py), each in its own colour; now and then
	// a motor scooter (SM_Scooter) in a bicycle's place.
	UStaticMesh* ScooterMesh = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Street/SM_Scooter.SM_Scooter"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	UInstancedStaticMeshComponent* Scooters = nullptr;
	if (ScooterMesh)
	{
		Scooters = NewObject<UInstancedStaticMeshComponent>(this, MakeUniqueObjectName(this, UInstancedStaticMeshComponent::StaticClass(), TEXT("Scooters")), RF_Transient);
		Scooters->ComponentTags.Add(GeneratedTag);
		Scooters->SetupAttachment(SceneRoot);
		Scooters->SetStaticMesh(ScooterMesh);
		Scooters->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Scooters->SetNumCustomDataFloats(8);
	}
	if (UStaticMesh* Bike = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Street/SM_Bicycle.SM_Bicycle"), nullptr, LOAD_NoWarn | LOAD_Quiet))
	{
		if (Street.Bicycles.Num() > 0)
		{
			UInstancedStaticMeshComponent* Bikes = NewObject<UInstancedStaticMeshComponent>(this, MakeUniqueObjectName(this, UInstancedStaticMeshComponent::StaticClass(), TEXT("Bicycles")), RF_Transient);
			Bikes->ComponentTags.Add(GeneratedTag);
			Bikes->SetupAttachment(SceneRoot);
			Bikes->SetStaticMesh(Bike);
			Bikes->SetCollisionEnabled(ECollisionEnabled::NoCollision);
			Bikes->SetNumCustomDataFloats(8);
			static const FLinearColor Frames[] = { FLinearColor(0.02f, 0.02f, 0.025f), FLinearColor(0.6f, 0.6f, 0.6f), FLinearColor(0.35f, 0.03f, 0.03f),
				FLinearColor(0.03f, 0.08f, 0.25f), FLinearColor(0.05f, 0.18f, 0.08f), FLinearColor(0.45f, 0.40f, 0.30f), FLinearColor(0.75f, 0.74f, 0.70f) };
			for (int32 Index = 0; Index < Street.Bicycles.Num(); ++Index)
			{
				const FStreetData::FFurniture& Item = Street.Bicycles[Index];
				const uint32 Hash = Hash32(uint32(Index) * 2654435761u + 7u);
				if (Scooters && (Hash >> 8) % 9u == 0u)
				{
					// a scooter upright on its centre stand, in one of the usual scooter colours
					static const FLinearColor Bodies[] = { FLinearColor(0.70f, 0.70f, 0.68f), FLinearColor(0.02f, 0.02f, 0.025f), FLinearColor(0.40f, 0.02f, 0.02f),
						FLinearColor(0.35f, 0.42f, 0.38f), FLinearColor(0.10f, 0.20f, 0.40f), FLinearColor(0.55f, 0.48f, 0.35f) };
					const int32 Scooter = Scooters->AddInstance(FTransform(FRotator(0.0, -Item.DirectionDeg, 0.0), FRouteData::ToWorld(Item.Position) + FVector(0, 0, 12.0)));
					const FLinearColor B = Bodies[(Hash >> 4) % UE_ARRAY_COUNT(Bodies)];
					const float Body[8] = { B.R, B.G, B.B, 0.5f, 0.0f, 0.0f, 0.0f, 0.0f };
					Scooters->SetCustomData(Scooter, MakeArrayView(Body, 8));
					continue;
				}
				// a parked bike leans a little on its stand
				const int32 Added = Bikes->AddInstance(FTransform(FRotator(0.0, -Item.DirectionDeg, 4.0 + (Hash & 3)), FRouteData::ToWorld(Item.Position) + FVector(0, 0, 12.0)));
				const FLinearColor C = Frames[Hash % UE_ARRAY_COUNT(Frames)];
				const float Floats[8] = { C.R, C.G, C.B, 0.5f, 0.0f, 0.0f, 0.0f, 0.0f };
				Bikes->SetCustomData(Added, MakeArrayView(Floats, 8));
			}
			Bikes->RegisterComponent();
		}
	}
	if (Scooters)
	{
		Scooters->RegisterComponent();
	}

	// Trees from the city's tree register, as instances of the meshes built by Tools/build-trees.py.
	constexpr int32 NumTreeKinds = 12;
	static const TCHAR* TreeNames[NumTreeKinds] = { TEXT("SM_Tree_Broadleaf"), TEXT("SM_Tree_Conifer"), TEXT("SM_Tree_Plane"),
		TEXT("SM_Tree_Lime"), TEXT("SM_Tree_Columnar"), TEXT("SM_Tree_Birch"), TEXT("SM_Tree_Ornamental"),
		TEXT("SM_Tree_Maple"), TEXT("SM_Tree_Chestnut"), TEXT("SM_Tree_Hornbeam"),
		TEXT("SM_Tree_Robinia"), TEXT("SM_Tree_Oak") };
	UStaticMesh* TreeMeshes[NumTreeKinds] = {};
	// large variants (<mesh>_L, smaller and more leaf cards) for trees scaled up more than 1.5x, so that the leaves of
	// a big plane tree are not twice the size of a small one's (Tools/build-trees.py)
	UStaticMesh* LargeTreeMeshes[NumTreeKinds] = {};
	for (int32 Type = 0; Type < NumTreeKinds; ++Type)
	{
		TreeMeshes[Type] = LoadObject<UStaticMesh>(nullptr, *FString::Printf(TEXT("/Game/Street/%s.%s"), TreeNames[Type], TreeNames[Type]),
			nullptr, LOAD_NoWarn | LOAD_Quiet);
		LargeTreeMeshes[Type] = LoadObject<UStaticMesh>(nullptr, *FString::Printf(TEXT("/Game/Street/%s_L.%s_L"), TreeNames[Type], TreeNames[Type]),
			nullptr, LOAD_NoWarn | LOAD_Quiet);
	}
	for (int32 Type = 0; Type < NumTreeKinds; ++Type)
	{
		if (!TreeMeshes[Type])
		{
			continue;
		}
		UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(this,
			MakeUniqueObjectName(this, UInstancedStaticMeshComponent::StaticClass(), TreeNames[Type]), RF_Transient);
		Instances->ComponentTags.Add(GeneratedTag);
		Instances->SetupAttachment(SceneRoot);
		Instances->SetStaticMesh(TreeMeshes[Type]);
		Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		// Leaf cards stay out of Lumen's surface cache: with ~2500 trees each card capture redrew 220k triangles and
		// the captures took 19 ms a frame while driving. Trees still cast shadows and are lit; they just do not
		// bounce light onto the street.
		Instances->bAffectDynamicIndirectLighting = false;
		Instances->RegisterComponent();
		UInstancedStaticMeshComponent* LargeInstances = nullptr;
		if (LargeTreeMeshes[Type])
		{
			LargeInstances = NewObject<UInstancedStaticMeshComponent>(this,
				MakeUniqueObjectName(this, UInstancedStaticMeshComponent::StaticClass(), *(FString(TreeNames[Type]) + TEXT("_L"))), RF_Transient);
			LargeInstances->ComponentTags.Add(GeneratedTag);
			LargeInstances->SetupAttachment(SceneRoot);
			LargeInstances->SetStaticMesh(LargeTreeMeshes[Type]);
			LargeInstances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
			LargeInstances->bAffectDynamicIndirectLighting = false;
			LargeInstances->RegisterComponent();
		}
		for (int32 Index = 0; Index < Street.Trees.Num(); ++Index)
		{
			const FStreetData::FTree& Tree = Street.Trees[Index];
			// a species whose mesh is missing falls back to the round broadleaf
			const int32 Kind = TreeMeshes[Tree.Kind] ? Tree.Kind : (Tree.bConifer && TreeMeshes[1] ? 1 : 0);
			if (Kind != Type)
			{
				continue;
			}
			// The meshes are 10 m tall with a 6 m crown; turn each tree a different way.
			const uint32 Hash = Hash32(uint32(Index) * 7919u + 13u);
			const double Variation = 0.9 + (Hash >> 8 & 0xFF) / 255.0 * 0.2;
			const FVector Scale(FMath::Clamp(Tree.Crown / 6.0, 0.35, 3.0) * Variation, FMath::Clamp(Tree.Crown / 6.0, 0.35, 3.0) * Variation,
				FMath::Clamp(Tree.Height / 10.0, 0.3, 3.0) * Variation);
			const bool bLarge = LargeInstances && FMath::Max(Scale.X, Scale.Z) > 1.5;
			(bLarge ? LargeInstances : Instances)->AddInstance(FTransform(FRotator(0.0, double(Hash % 360u), 0.0), FRouteData::ToWorld(Tree.Position), Scale));
		}
	}
}

void ATrampilotRoute::BuildOverheadLine()
{
	FTrampilotMeshBuffers Poles, Wires;
	for (const TObjectPtr<USplineComponent>& SplinePtr : TrackSplines)
	{
		const USplineComponent& Spline = *SplinePtr;
		const double Length = Spline.GetSplineLength();

		// Contact wire above the track centre.
		constexpr double WireStep = 400.0;
		FVector Prev = FVector::ZeroVector;
		for (double S = 0.0; S <= Length; S += WireStep)
		{
			const FVector P = FTrackFrame(Spline, S).Location + FVector(0, 0, WireHeight);
			if (S > 0.0)
			{
				Wires.AddTube(Prev, P, 0.9);
			}
			Prev = P;
		}

		// Poles on the kerb side with a bracket arm reaching over the track.
		for (double S = PoleSpacing * 0.5; S < Length; S += PoleSpacing)
		{
			const FTrackFrame F(Spline, S);
			const FVector Base = F.Location + F.Right * PoleOffset;
			Poles.AddPrism(Base, 11.0, 10, PoleHeight);
			Poles.AddPrism(Base, 17.0, 10, 40.0);   // base collar
			const FVector ArmStart = Base + FVector(0, 0, ArmHeight);
			const FVector ArmEnd = F.Location - F.Right * 35.0 + FVector(0, 0, ArmHeight);
			Poles.AddTube(ArmStart, ArmEnd, 3.5);
			Wires.AddTube(Base + FVector(0, 0, PoleHeight - 25.0), ArmEnd + F.Right * 60.0, 0.6);   // stay wire
			Wires.AddTube(F.Location + FVector(0, 0, ArmHeight - 3.0), F.Location + FVector(0, 0, WireHeight), 0.8);   // dropper
		}
	}
	AddMesh(TEXT("OverheadPoles"), Poles, SolidMaterial(FLinearColor(0.2f, 0.23f, 0.22f), 0.55f, 0.7f));
	AddMesh(TEXT("OverheadWires"), Wires, SolidMaterial(FLinearColor(0.07f, 0.06f, 0.055f), 0.5f, 0.6f), false);
}
