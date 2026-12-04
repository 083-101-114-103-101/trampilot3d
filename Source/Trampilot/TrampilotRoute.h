#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "RouteData.h"
#include "TrampilotRoute.generated.h"

class UMaterialInterface;
class UProceduralMeshComponent;
class USplineComponent;
struct FTrampilotMeshBuffers;

/**
 * Builds a drivable route section from a route data file: track splines, rails, overhead line,
 * stops, roads and extruded buildings. Everything is generated at load time, so the level only
 * needs one of these actors (the game mode spawns one if the level has none).
 *
 * Surfaces use the materials in /Game/Materials (created by Tools/setup-graphics.py). They are
 * world-aligned, so the generated meshes need no texture coordinates except the facade grid
 * (UV1: X = window bay, Y = floor). If a material is missing, a flat colour is used instead.
 */
UCLASS()
class TRAMPILOT_API ATrampilotRoute : public AActor
{
	GENERATED_BODY()

public:
	ATrampilotRoute();

	virtual void OnConstruction(const FTransform& Transform) override;
	virtual void BeginPlay() override;

	/** Route data file, relative to the project's Content folder. */
	UPROPERTY(EditAnywhere, Category = "Route")
	FString DataFile = TEXT("Data/Route_EscherWyss_Limmatplatz.json");

	/** Generate roads and buildings (turn off to look at the track alone). */
	UPROPERTY(EditAnywhere, Category = "Route")
	bool bBuildCity = true;

	/**
	 * Use the real city meshes in /Game/City (built from Stadt Zürich's 3D data by Tools/zurich/build_city.py)
	 * when they exist. Otherwise, or with -GeneratedCity on the command line, a simple city is generated.
	 * The walls of the real city are clean surfaces with modelled windows placed from the facade description
	 * (Tools/zurich/build_facades.py); -PhotoWalls shows the flight photos on the walls instead, to compare.
	 */
	UPROPERTY(EditAnywhere, Category = "Route")
	bool bUseRealCity = true;

	/** City cells nearer the camera than this are loaded (m; -CellRadius=). See UTrampilotCityCells. */
	UPROPERTY(EditAnywhere, Category = "Route")
	double CellLoadRadius = 1500.0;

	/** A loaded city cell stays until it is further from the camera than this (m; -CellKeep=). */
	UPROPERTY(EditAnywhere, Category = "Route")
	double CellKeepRadius = 2000.0;

	/** Generate overhead line poles and contact wire. */
	UPROPERTY(EditAnywhere, Category = "Route")
	bool bBuildOverheadLine = true;

	/** Rebuilds all generated geometry from the data file. */
	UFUNCTION(CallInEditor, Category = "Route")
	void Build();

	bool IsBuilt() const { return bBuilt; }
	int32 GetNumTracks() const { return TrackSplines.Num(); }
	USplineComponent* GetTrackSpline(int32 TrackIndex) const;
	const FRouteTrack* GetTrack(int32 TrackIndex) const;
	int32 GetNumStops(int32 TrackIndex) const;

	/** Distance in cm along the track spline where the front of the tram should stop. */
	double GetStopDistance(int32 TrackIndex, int32 StopIndex) const;

	const FString& GetAttribution() const { return Data.Attribution; }
	double GetLatitude() const { return Data.Latitude; }
	double GetLongitude() const { return Data.Longitude; }
	bool HasRealCity() const { return bRealCity; }

	/**
	 * Night lighting of the street (0 by day, 1 at night): all lamp heads glow, and the lamps nearest to the
	 * viewer light the street with real lights from a small pool. Called by ATrampilotWeather every frame.
	 */
	/** The stop displays count down to the next trams of lines 4, 13 and 17 (call every few seconds). */
	void UpdateDepartures(double GameSeconds);
	void SetNight(float Night, const FVector& ViewLocation);

private:
	UPROPERTY(VisibleAnywhere, Category = "Route")
	TObjectPtr<USceneComponent> SceneRoot;

	UPROPERTY(Transient)
	TArray<TObjectPtr<USplineComponent>> TrackSplines;

	/** Keeps loaded and dynamic materials alive. */
	UPROPERTY(Transient)
	TArray<TObjectPtr<UMaterialInterface>> Materials;

	/** Lights that move to the street lamps nearest to the viewer at night. */
	UPROPERTY(Transient)
	TArray<TObjectPtr<class USpotLightComponent>> LampLights;

	UPROPERTY(Transient)
	TObjectPtr<class UMaterialInstanceDynamic> LampHeadMaterial;

	/** Underside of every lamp head, actor space. */
	TArray<FVector> LampPositions;
	float AppliedNight = -1.0f;
	double NextLampUpdate = 0.0;

	FRouteData Data;
	FStreetData Street;
	TArray<TArray<double>> StopDistances;
	bool bBuilt = false;
	bool bRealCity = false;

	void ClearGenerated();
	int32 SpawnCityMeshes(bool bPhotoWalls);

	/**
	 * Starts the city cells of the city-wide build (Cells_*.json next to the route file, /Game/City/Cells): they
	 * are loaded round the camera while the game runs, and their far ground is shown elsewhere. -NoCells turns it
	 * off. Returns the number of cells known.
	 */
	int32 SpawnCityCells();

	/** Squares of the route build's ground tiles in local metres (x east, y north), filled by SpawnCityMeshes. */
	TArray<FBox2D> RouteGroundTiles;

	UPROPERTY(Transient)
	TObjectPtr<class UTrampilotCityCells> CityCells;

	/**
	 * Places the windows, doors, shop fronts and bands of the facade description (Facades_*.json next to the
	 * route file) as instances of the parts in /Game/Facade. Returns the number of instances.
	 */
	int32 BuildFacades();
	UProceduralMeshComponent* AddMesh(FName Name, const FTrampilotMeshBuffers& Buffers, UMaterialInterface* Material, bool bCastShadow = true);

	/** Flat-colour material (uses /Game/Materials/M_Solid, or the engine's basic shape material as a fallback). */
	UMaterialInterface* SolidMaterial(const FLinearColor& Color, float Roughness = 0.8f, float Metallic = 0.0f);

	/** Textured material from /Game/Materials, or a flat colour if the asset does not exist yet. */
	UMaterialInterface* SurfaceMaterial(const TCHAR* Name, const FLinearColor& FallbackColor, float FallbackRoughness = 0.9f);

	void BuildTracks();
	void BuildGround();
	void BuildHinterland();
	UPROPERTY(Transient) TArray<TObjectPtr<class UTextRenderComponent>> DepartureTexts;
	TArray<uint32> DepartureSeeds;
	void BuildRoads();
	void BuildBuildings();
	void BuildStops();
	void BuildOverheadLine();
	void BuildRealStreet();
};
