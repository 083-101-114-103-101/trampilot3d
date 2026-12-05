#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "Engine/StreamableManager.h"
#include "InstanceDataTypes.h"
#include "TrampilotCityCells.generated.h"

class UInstancedStaticMeshComponent;
class UMaterialInterface;
class UProceduralMeshComponent;
class UStaticMesh;
class UStaticMeshComponent;
class FJsonValue;

/**
 * The city round the route build, cell by cell (Docs/citywide-pipeline.md, sections 4c and 6).
 *
 * Cells_<route>.json (Tools/import-cells.py) lists every cell of the city-wide build: its square, and where it is
 * imported its ground and its building shells in /Game/City/Cells. Nothing of that is loaded at the start. While
 * the game runs, the cells within LoadRadius of the camera are loaded in the background and shown, with the trees
 * of Data/Cells/<id>.json as instances of the route's tree meshes; a cell is removed again once it is further
 * away than KeepRadius.
 *
 * Where a cell is not shown, its far ground is: the terrain on a 16 m lattice (32 m far from the route) with the
 * land survey's cover as colour, from Cells_<route>.far. Its points are points of the cells' own ground, so a
 * loaded cell and the far ground beside it meet without a step. Squares under the route build's own ground tiles
 * are left out of both.
 *
 * The buildings of the whole city stand on it from far away: CellBuildings_<route>.far (Tools/zurich/build_far.py)
 * holds every cell's buildings as upright prisms in their roof and wall colours. They become one static mesh per
 * 4 x 4 cells, made in the first seconds of the game. While a cell's own shells are shown its prisms are folded
 * away by the material (M_CellFar: a bit per cell in the component's custom primitive data), so nothing is
 * built again while driving.
 */
UCLASS()
class TRAMPILOT_API UTrampilotCityCells : public UActorComponent
{
	GENERATED_BODY()

public:
	UTrampilotCityCells();

	/** Cells nearer the camera than this are loaded (m). */
	double LoadRadius = 1500.0;

	/** A loaded cell stays until it is further away than this (m). */
	double KeepRadius = 2000.0;

	/** The parked cars of a shown cell are in the scene only this near the camera or the tram (m): thousands of
	 *  non-Nanite cars cost the virtual shadow maps ~10 fps. They leave 100 m further out. */
	double ParkedRadius = 350.0;

	/**
	 * Reads the list and the far ground and builds the far ground. Components are attached to AttachTo and carry
	 * Tag. RouteGround: the squares of the route build's ground tiles (local metres, x east, y north); RouteBox:
	 * the box of the track. Returns the number of cells known.
	 */
	int32 Setup(const FString& ListPath, const TArray<FBox2D>& RouteGround, const FBox2D& RouteBox,
		USceneComponent* AttachTo, UMaterialInterface* FarMaterial, FName Tag);

	/** Lowest ground of the cells within Reach of a point (local metres); false where no cell is. */
	bool LowestGround(double X, double Y, double Reach, double& OutZ) const;

	/** The route's street-light materials (pole, lamp panel): the cells' street lights (Tools/zurich/cell_lamps.py)
	 *  are shown with them from now on. */
	void SetLampMaterials(UMaterialInterface* PoleMaterial, UMaterialInterface* HeadMaterial, UMaterialInterface* GlassMaterial = nullptr,
		UMaterialInterface* LightStoneMaterial = nullptr, UMaterialInterface* DarkStoneMaterial = nullptr, UMaterialInterface* WaterMaterial = nullptr,
		UMaterialInterface* WhitePaintMaterial = nullptr, UMaterialInterface* BluePaintMaterial = nullptr,
		UMaterialInterface* YellowPaintMaterial = nullptr,
		UMaterialInterface* KerbMaterial = nullptr,
		UMaterialInterface* HydrantMaterial = nullptr, UMaterialInterface* SignalRed = nullptr, UMaterialInterface* SignalGreen = nullptr);

	/** Adds where the street lights of the shown cells shine from (the route's frame, cm), for the route's pool of lights. */
	void GatherLampLights(TArray<FVector>& Out) const;

	int32 NumCells() const { return Cells.Num(); }
	int32 NumShown() const { return ShownCells; }

	virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;
	virtual void OnComponentDestroyed(bool bDestroyingHierarchy) override;

private:
	enum class ECellState : uint8 { Idle, Loading, Shown };

	struct FCell
	{
		FString Id;
		FIntPoint Index = FIntPoint::ZeroValue;      // of the 256 m grid
		FBox2D Square = FBox2D(ForceInit);            // local metres
		FSoftObjectPath Ground, Shells;
		int32 NumTrees = 0;
		int32 NumParked = 0;                          // parked cars (Tools/zurich/cell_parked.py)
		int32 NumLamps = 0;                           // street lights (Tools/zurich/cell_lamps.py)
		int32 NumTram = 0;                            // rails and overhead line off the route (Tools/zurich/cell_tram.py)
		int32 Far = INDEX_NONE;                       // place in the far ground file
		uint8 RouteQuarters = 0;                      // bit qx + 2 * qy: that quarter lies under the route build's ground
		bool bBelt = false;
		bool bFine = false;                           // far ground at 16 m instead of 32 m
		bool bGroundShown = false;                    // its own ground mesh is in the scene (the far ground leaves the cell out)
		bool bShellsShown = false;                    // its own shells are in the scene (its far buildings are folded away)
		int64 FarBuildings = INDEX_NONE;              // where its prisms start in the far buildings file
		int32 NumFarBuildings = 0;
		float MinZ = 0.0f;
		ECellState State = ECellState::Idle;
		TSharedPtr<FStreamableHandle> Handle;
		TArray<TWeakObjectPtr<UStaticMeshComponent>> Meshes;
		TArray<TPair<int32, FPrimitiveInstanceId>> Trees;    // (tree component, instance)
		TArray<TPair<int32, FPrimitiveInstanceId>> Parked;   // (car component, instance) while near
		TArray<TArray<FTransform>> ParkedTransforms;         // per car model, read with the cell
		TArray<TArray<float>> ParkedFloats;
		TArray<TPair<int32, FPrimitiveInstanceId>> Lamps;    // (lamp component, instance)
		TArray<FVector> LampLights;                          // where its lights shine from (route frame, cm)
		bool Loadable() const { return Ground.IsValid() || Shells.IsValid() || NumTrees > 0 || NumParked > 0 || NumLamps > 0 || NumTram > 0; }
	};

	struct FBlock
	{
		TArray<int32> Cells;
		TWeakObjectPtr<UProceduralMeshComponent> Mesh;
		bool bDirty = true;
		FIntPoint Index = FIntPoint::ZeroValue;       // of the grid of blocks
		TWeakObjectPtr<UStaticMeshComponent> Buildings;      // the far buildings of its cells
		bool bBuildingsPending = false;               // still to be made
		uint32 HiddenCells = 0;                       // bit x + 4 * y of a cell in the block: its far buildings are folded away
	};

	TArray<FCell> Cells;
	TMap<FIntPoint, int32> CellAt;
	TMap<FIntPoint, FBlock> Blocks;                   // far ground, 4 x 4 cells each
	TArray<uint8> FarData;
	TArray<uint8> FarBuildingData;                    // CellBuildings_<route>.far, until every block has its mesh
	int32 FarBuildingBlocks = 0, FarBuildingBlocksPending = 0;
	int64 FarBuildingTriangles = 0, FarBuildingVertices = 0;
	double FarBuildingSeconds = 0.0;
	bool bFarBuildingShadows = false;
	int32 FarPoints = 17;
	int32 FarBytes = 17 * 17 * 5;
	double CellSize = 256.0;

	FStreamableManager Streamable;
	FString DataDir;
	FName GeneratedTag;
	int32 ShownCells = 0, LoadingCells = 0, ShownTrees = 0, ShownParked = 0;
	int32 LoggedShown = -1;
	double StartSeconds = -1.0, NextLogSeconds = 0.0;

	/** All cells in reach are shown and the far ground is up to date for these places of camera and tram. */
	bool bSettled = false;
	FVector2D SettledCamera = FVector2D::ZeroVector, SettledPawn = FVector2D::ZeroVector;

	UPROPERTY(Transient)
	TObjectPtr<USceneComponent> Parent;

	UPROPERTY(Transient)
	TObjectPtr<UMaterialInterface> FarGroundMaterial;

	/** M_CellFar (Tools/import-cells.py): vertex colour, and the prisms of shown cells folded away. */
	UPROPERTY(Transient)
	TObjectPtr<UMaterialInterface> FarBuildingMaterial;

	/** Tree meshes of the route (kind * 2, + 1 for the large variant), one component each for all cells. */
	UPROPERTY(Transient)
	TArray<TObjectPtr<UInstancedStaticMeshComponent>> TreeComponents;

	/** The street's car models (TrampilotCars), one component each for the parked cars of all cells. */
	UPROPERTY(Transient)
	TArray<TObjectPtr<UInstancedStaticMeshComponent>> CarComponents;

	/** The street lights of all cells: pole, arm, lamp panel. */
	UPROPERTY(Transient)
	TArray<TObjectPtr<UInstancedStaticMeshComponent>> LampComponents;

	bool ViewPoint(FVector2D& OutCamera, FVector2D& OutPawn) const;
	void Show(FCell& Cell);
	void Hide(FCell& Cell);
	/** The cell's trees and parked cars from Data/Cells/<id>.json into the shared components. */
	void AddTrees(FCell& Cell);
	void AddParked(FCell& Cell, const TArray<TSharedPtr<FJsonValue>>& Rows);
	void ShowParked(FCell& Cell);
	void AddTram(FCell& Cell, const TArray<TSharedPtr<FJsonValue>>& Rows);
	void AddLamps(FCell& Cell, const TArray<TSharedPtr<FJsonValue>>& Rows);

	/** Takes instances (component, id) out of shared components. */
	static void RemoveInstances(TArray<TPair<int32, FPrimitiveInstanceId>>& Instances, const TArray<TObjectPtr<UInstancedStaticMeshComponent>>& Components);
	void Release(FCell& Cell);
	void BuildBlock(FBlock& Block);

	/** Reads the table of the far buildings file and marks the blocks that have any. */
	void ReadFarBuildings(const FString& Path);

	/** One static mesh of the prisms of the block's cells. */
	void BuildFarBuildings(FBlock& Block);

	/** The cell's shells came or went: its far buildings go or come. */
	void SetFarBuildingsHidden(const FCell& Cell, bool bHidden);
	FBlock* BlockOf(const FCell& Cell);
	float FarHeight(const FCell& Cell, int32 Row, int32 Column) const;

	/** As FarHeight, and for a point just outside the cell the neighbouring cell's; false where there is none. */
	bool FarHeightAround(const FCell& Cell, int32 Row, int32 Column, float& Out) const;

	/** Cover at a far ground point (carriageway, pavement, green; 0..1), shared with the neighbours on an edge. */
	FVector3f FarCover(const FCell& Cell, int32 Row, int32 Column) const;
};
